import lan.rgs.*;
import java.nio.*;
import java.util.*;

// A synthetic JVM comparison of just the GL-thread chroma and feature work.
// Excludes sensors, GLSurfaceView, JPEG, networking and PC fusion.
class CaptureBench {
    static final int W=320, H=240, STRIDE=672, N=1024;
    static final ByteBuffer a=ByteBuffer.allocateDirect(STRIDE*H);
    static final ByteBuffer b=ByteBuffer.allocateDirect(STRIDE*H);
    static final IntBuffer ids=ByteBuffer.allocateDirect(4*N).asIntBuffer();
    static final FloatBuffer points=ByteBuffer.allocateDirect(16*N).asFloatBuffer();
    static final ChromaPlane u=new ChromaPlane(), v=new ChromaPlane();
    static final CloudSnapshot cloud=new CloudSnapshot();
    static final byte[] old=new byte[W*H*2], out=new byte[old.length];
    static final World world=new World(1,new float[3],new float[]{0,0,0,1},0,List.of());
    static volatile List<Feature> reference, result;
    static void before() {
        PacketKt.copyPlane(a,STRIDE,2,W,H,old,1,2);
        PacketKt.copyPlane(b,STRIDE,2,W,H,old,0,2);
        reference=PacketKt.selectFeatures(ids.duplicate(),points.duplicate());
    }
    static void snapshot() {
        u.snapshot(a,STRIDE,2,W,H);
        v.snapshot(b,STRIDE,2,W,H);
        cloud.snapshot(1000,1000,ids.duplicate(),points.duplicate());
    }
    static void worker() {
        u.interleave(out,1);
        v.interleave(out,0);
        result=cloud.attach(world).getFeatures();
    }
    public static void main(String[] args) {
        Random r=new Random(42);
        for(int i=0;i<a.capacity();i++) { a.put(i,(byte)r.nextInt()); b.put(i,(byte)r.nextInt()); }
        for(int i=0;i<N;i++) {
            ids.put(i,i);
            for(int j=0;j<4;j++) points.put(4*i+j,.5f+.5f*r.nextFloat());
        }
        long[][] ns=new long[3][1000];
        for(int i=-500;i<ns[0].length;i++) {
            long t=System.nanoTime();
            before();
            long mid=System.nanoTime();
            snapshot();
            long end=System.nanoTime();
            worker();
            long done=System.nanoTime();
            if(i>=0) { ns[0][i]=mid-t; ns[1][i]=end-mid; ns[2][i]=done-end; }
        }
        if (!Arrays.equals(old,out) || !reference.equals(result)) throw new AssertionError();
        for(int i=0;i<3;i++) {
            Arrays.sort(ns[i]);
            System.out.printf(Locale.ROOT,"%s: p50=%.3f ms p95=%.3f ms%n",
                new String[]{"old camera","new camera","new worker"}[i],ns[i][500]/1e6,ns[i][950]/1e6);
        }
        System.out.println("Chroma and feature outputs match");
    }
}
