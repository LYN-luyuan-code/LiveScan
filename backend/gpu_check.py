"""Exercise the actual OpenGL paths with synthetic data and no network or scan files."""

import asyncio
from io import BytesIO

from PIL import Image

from .demo import packet
from .server import Studio


async def check():
    studio = Studio("isolated")
    try:
        _, ack = await studio.accept(packet(raw=True), 0)
        jpeg = await studio.render((0, 0, 1.4, "orbit"))
        with Image.open(BytesIO(jpeg)) as image:
            image.load()
            low, high = image.convert("L").getextrema()
            if image.size != (960, 640) or not ack["points"] or low == high:
                raise RuntimeError("Synthetic preview failed")
        info = studio.info()
        version = studio.renderer.ctx.version_code
        print("OpenGL:", info["gpu"], f"{version // 100}.{version // 10 % 10}")
        print("Synthetic points:", ack["points"], "JPEG:", len(jpeg), "bytes")
        for name in ("gpu_filter", "gpu_clean", "gpu_order", "native_fusion"):
            print(name, "ON" if info[name] else "OFF")
        if "nvidia" not in info["gpu"].lower():
            print(
                "For GeForce, select High performance for Python in Windows Graphics settings."
            )
        if not all(info[k] for k in ("gpu_filter", "gpu_clean", "gpu_order")):
            print(
                "CPU fallback active. Check your OpenGL driver and RGSCAN environment settings."
            )
        print(
            "OpenGL scan and preview OK. Optional CUDA is checked by Enable-CUDA.cmd."
        )
    finally:
        await studio.close()


if __name__ == "__main__":
    asyncio.run(check())
