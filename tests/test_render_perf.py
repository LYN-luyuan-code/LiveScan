"""Isolated two-view GL checks. Run python -m tests.test_render_perf for timings."""

import asyncio
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import numpy as np
import pytest
from PIL import Image

from backend.render import Renderer
from backend.visibility import encode, with_observations

FOLLOW = (0.0, 0.0, 1.4, "follow")
ORBIT = (23.0, 10.0, 1.15, "orbit", (0.0, 0.0, -2.5, 4.7))
RIG = {
    "position": np.zeros(3, "f"),
    "forward": np.array([0, 0, -1], "f"),
    "grid_y": -0.64,
    "trail": np.array([[-0.22, 0, 0.3], [0, 0, 0]], "f"),
}


def panel(count):
    rng = np.random.default_rng(987)
    data = np.zeros((count, 11), "f")
    data[:, :2] = rng.uniform((-2.4, -1.1), (2.4, 1.3), (count, 2))
    x, y = data[:, :2].T
    data[:, 2] = -2.5 + 0.4 * np.cos(3 * x) * np.sin(4 * y)
    data[:, 3] = x * 0.18 + 0.5
    data[:, 4] = y * 0.38 + 0.5
    data[:, 5] = 0.56 + np.cos(x * 2.0) * 0.36
    data[:, 6] = 0.0075
    data[:, 7] = 2
    data[:, 10] = 1
    data = with_observations(data, encode(-data[:, :3]))
    data.flags.writeable = False
    return data


def reference(renderer, data, view):
    """Use the original, tightly packed three-channel path as an oracle."""
    renderer._render(data, view, RIG)
    pixels = renderer.fb.read(components=3, alignment=1)
    out = io.BytesIO()
    with Image.frombytes("RGB", renderer.size, pixels) as img:
        img.save(out, "JPEG", quality=84)
    return out.getvalue()


@pytest.mark.parametrize("gpu_order", [False, True])
def test_interleaved_views_and_new_snapshot(gpu_order):
    with ThreadPoolExecutor(1) as worker:
        renderer = worker.submit(Renderer, 465, 317, gpu_order=gpu_order).result()
        a, b = panel(20_000), panel(4_300)
        empty = np.empty((0, 11), "f")
        requests = [
            (a, FOLLOW),
            (a, ORBIT),
            (b, FOLLOW),
            (empty, ORBIT),
            (b, ORBIT),
            (a, FOLLOW),
        ]
        expected = [
            worker.submit(reference, renderer, *req).result() for req in requests
        ]
        assert len(set(expected)) == 5
        original = set(renderer._free)

        async def burst():
            return await asyncio.gather(
                *(
                    renderer.draw_async(worker, data, view, RIG)
                    for data, view in requests
                )
            )

        assert asyncio.run(burst()) == expected
        assert set(renderer._free) == original and len(renderer._free) == len(original)
        assert worker.submit(renderer.draw, a, FOLLOW, RIG).result() == expected[0]
        assert renderer.snapshot is a
        assert worker.submit(renderer.draw, empty, ORBIT, RIG).result() == expected[3]
        assert renderer.snapshot is None


def test_shutdown_during_gl_draw(monkeypatch):
    with ThreadPoolExecutor(1) as worker:
        renderer = worker.submit(Renderer, 384, 256).result()
        data = panel(8_000)
        expected = worker.submit(reference, renderer, data, ORBIT).result()
        original = set(renderer._free)
        render = renderer._render

        def last_render(*args):
            render(*args)
            worker.shutdown(wait=False)

        monkeypatch.setattr(renderer, "_render", last_render)
        assert asyncio.run(renderer.draw_async(worker, data, ORBIT)) == expected
        assert set(renderer._free) == original


def test_disconnected_viewer_returns_queued_transfer(monkeypatch):
    with ThreadPoolExecutor(1) as worker:
        renderer = worker.submit(Renderer, 384, 256).result()
        if not renderer._free:
            pytest.skip("GL pixel transfer buffers unavailable")
        original = set(renderer._free)
        data = panel(10_000)
        expected = worker.submit(reference, renderer, data, FOLLOW).result()
        release = threading.Event()
        render = renderer._render

        async def disconnect():
            loop = asyncio.get_running_loop()
            queued = asyncio.Event()

            def render_then_block(*args):
                render(*args)
                # The executor will pause *before* reading the queued transfer.
                worker.submit(loop.call_soon_threadsafe, queued.set)
                worker.submit(release.wait, 5)

            monkeypatch.setattr(renderer, "_render", render_then_block)
            task = asyncio.create_task(renderer.draw_async(worker, data, ORBIT, RIG))
            try:
                await asyncio.wait_for(queued.wait(), timeout=4)
                assert len(renderer._free) == 1
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                monkeypatch.setattr(renderer, "_render", render)
                release.set()
            await loop.run_in_executor(worker, lambda: None)
            assert len(renderer._free) == 2 and set(renderer._free) == original
            assert await renderer.draw_async(worker, data, FOLLOW, RIG) == expected

        asyncio.run(disconnect())


async def compare(worker, renderer, count):
    frames = [panel(count), panel(count)]
    views = (FOLLOW, ORBIT)
    loop = asyncio.get_running_loop()
    timings = {"synchronous_rgb": [], "synchronous_rgbx": [], "pipelined_rgbx": []}
    last = None
    for i in range(34):
        for j, method in enumerate(timings):
            # Always upload the next immutable snapshot, as for a moving scan.
            data = frames[(i + j) % 2]
            start = perf_counter()
            if method == "pipelined_rgbx":
                jobs = [renderer.draw_async(worker, data, view, RIG) for view in views]
            elif method == "synchronous_rgbx":
                jobs = [
                    loop.run_in_executor(worker, renderer.draw, data, view, RIG)
                    for view in views
                ]
            else:
                jobs = [
                    loop.run_in_executor(worker, reference, renderer, data, view)
                    for view in views
                ]
            images = await asyncio.gather(*jobs)
            elapsed = 1000 * (perf_counter() - start)
            if i >= 4:
                timings[method].append(elapsed)
            if last is not None:
                assert images == last
            last = images
    print(
        count,
        "points, two 960x640 JPEGs P50 and P95 (ms)",
        {
            k: np.round(np.percentile(v, [50, 95]), 2).tolist()
            for k, v in timings.items()
        },
    )


if __name__ == "__main__":
    with ThreadPoolExecutor(1) as worker:
        renderer = worker.submit(Renderer).result()
        print(renderer.name, renderer.gpu_order, len(renderer._free))
        for n in (180_000, 400_000):
            asyncio.run(compare(worker, renderer, n))
