/* Optional x64 CPU fusion. Python owns every buffer. Rows contain 11 floats.
 * Keep the same key layout, probe order and per-frame weighting as Map. */
#include <stdint.h>

enum { STRIDE = 11, SIGMA = 6, WEIGHT = 7 };

static inline int cell(float x) {
    int i = (int)x;
    return i - ((float)i > x);
}

/* INT64_MAX sorts after every valid 63-bit voxel, including negative XYZ. */
__declspec(dllexport)
int rg_voxel_keys(const float *points, int n, float edge, int64_t *keys) {
    if (!(edge > 0) || n < 0) return -1;
    int count = 0;
    for (int i = 0; i < n; ++i, points += STRIDE) {
        int ok = points[WEIGHT] > 0;
        for (int k=0; k<STRIDE; ++k) ok &= __builtin_isfinite(points[k]);
        if (!ok) {
            keys[i] = INT64_MAX;
            continue;
        }
        float x = points[0]/edge, y = points[1]/edge, z = points[2]/edge;
        if (x < -1048576 || x >= 1048576 || y < -1048576 || y >= 1048576 ||
            z < -1048576 || z >= 1048576) return -1;
        keys[i] = (int64_t)cell(x)*(INT64_C(1)<<42) +
                  (int64_t)cell(y)*(INT64_C(1)<<21) + cell(z);
        ++count;
    }
    return count;
}

/* A single depth frame spans much less than the whole map. Stable counting
 * passes on Z, Y, X sort its occupied bins without comparing individual rows.
 * Each histogram wraps at 2048 bins, so a negative coordinate crossing zero
 * costs no extra pass. Wider frames fall back to NumPy's stable int64 sort. */
__declspec(dllexport)
int rg_voxel_order(const int64_t *keys, int n, int64_t *order, int32_t *temp) {
    enum { BINS=2048, MASK=BINS-1, AXIS=(1<<21)-1 };
    // Shift each signed 21-bit term to [0,2^21). The bias is a multiple
    // of BINS in every term, so its low 11 bits are unchanged.
    const uint64_t bias = (UINT64_C(1)<<62) + (UINT64_C(1)<<41) + (UINT64_C(1)<<20);
    int hist[3][BINS] = {0};
    unsigned lo[3] = {AXIS, AXIS, AXIS}, hi[3] = {0};
    uint64_t previous = 0;
    unsigned disorder = 0;
    int good = 0;
    for (int i=0; i<n; ++i) {
        if (keys[i] == INT64_MAX) continue;
        uint64_t code = (uint64_t)keys[i] + bias;
        if (disorder != 7) {
            const uint64_t yz = (UINT64_C(1)<<42)-1;
            disorder |= (code & AXIS) < (previous & AXIS);
            disorder |= ((code & yz) < (previous & yz)) << 1;
            disorder |= (code < previous) << 2;
            previous = code;
        }
        ++good;
        for (int d=0; d<3; ++d, code>>=21) {
            unsigned axis = code & AXIS;
            if (axis < lo[d]) lo[d] = axis;
            if (axis > hi[d]) hi[d] = axis;
            ++hist[d][axis & MASK];
        }
    }
    // Skip already ordered suffixes (common with raster and rebin inputs).
    int begin = !(disorder&4) ? 3 : !(disorder&2) ? 2 : !(disorder&1) ? 1 : 0;
    int passes = 0;
    for (int d=begin; d<3; ++d) {
        if (hi[d]-lo[d] >= BINS) return 0;
        passes += hi[d]!=lo[d];
    }
    if (!passes) {
        int next=0;
        for (int i=0; i<n; ++i)
            if (keys[i]!=INT64_MAX) order[next++] = i;
        return 1;
    }
    int32_t *src = 0;
    for (int d=begin; d<3; ++d) {
        if (lo[d]==hi[d]) continue;
        int off=0, *bin=hist[d];
        for (unsigned a=lo[d]; a<=hi[d]; ++a) {
            int count = bin[a & MASK];
            bin[a & MASK] = off;
            off += count;
        }
        // Intermediates use 32-bit indices; only the last pass widens them.
        int32_t *dst = src == temp ? temp+n : temp;
        --passes;
        int shift=21*d;
        if (src) {
            for (int i=0; i<good; ++i) {
                int row = src[i];
                unsigned b = (((uint64_t)keys[row]+bias)>>shift) & MASK;
                int slot = bin[b]++;
                if (passes) dst[slot] = row;
                else order[slot] = row;
            }
        } else {
            for (int i=0; i<n; ++i) {
                if (keys[i]==INT64_MAX) continue;
                unsigned b = (((uint64_t)keys[i]+bias)>>shift) & MASK;
                int slot = bin[b]++;
                if (passes) dst[slot] = i;
                else order[slot] = i;
            }
        }
        src = dst;
    }
    return 1;
}

static inline uint32_t hash_cell(uint64_t h) {
    h = (h ^ (h>>30))*UINT64_C(0xbf58476d1ce4e5b9);
    h = (h ^ (h>>27))*UINT64_C(0x94d049bb133111eb);
    return (uint32_t)(h ^ (h>>31));
}

/* Read-only streaming pass. Reach is needed after fusion, including when
 * only the camera moved. Don't copy the 11-float rows into a dense XYZ array. */
__declspec(dllexport)
int rg_live_metrics(const float *rows, int n, const float *eye, float *reach2,
                    const int64_t *keys, uint32_t *ranks, float *dist2) {
    float peak = 0;
    if (dist2) {
        for (int i=0; i<n; ++i, rows+=STRIDE) {
            float x=rows[0]-eye[0], y=rows[1]-eye[1], z=rows[2]-eye[2];
            dist2[i]=x*x + y*y + z*z;
            ranks[i]=hash_cell((uint64_t)keys[i]);
        }
    } else {
        for (int i=0; i<n; ++i, rows+=STRIDE) {
            float x=rows[0]-eye[0], y=rows[1]-eye[1], z=rows[2]-eye[2];
            float d=x*x + y*y + z*z;
            if (d>peak) peak=d;
        }
        *reach2=peak;
    }
    return n;
}

/* Resolve a sorted batch against the read-only table after a rolled-back
 * overflow. Equal keys, including duplicates of existing voxels, get one
 * candidate ID. Buffers have room for size+n scores and n sample IDs. */
__declspec(dllexport)
int rg_live_candidates(const float *points, const int64_t *keys, const int64_t *order,
                       int n, int size, uint32_t mask, const int64_t *codes,
                       const int32_t *table, const float *eye, uint32_t *ranks,
                       float *dist2, int32_t *ids) {
    int count=size;
    for (int i=0; i<n;) {
        if (i+48<n)
            __builtin_prefetch(table + (hash_cell(keys[order[i+48]]) & mask), 0, 2);
        int64_t key=keys[order[i]];
        uint32_t rank=hash_cell(key), slot=rank & mask;
        while (table[slot] && codes[table[slot]-1]!=key) slot=(slot+1)&mask;
        int row=table[slot]-1;
        if (row<0) {
            row=count++;
            const float *p=points+STRIDE*order[i];
            float x=p[0]-eye[0], y=p[1]-eye[1], z=p[2]-eye[2];
            ranks[row]=rank;
            dist2[row]=x*x + y*y + z*z;
        }
        do { ids[i++]=row; } while (i<n && keys[order[i]]==key);
    }
    return count;
}

static inline uint32_t find_row(int row, const int64_t *codes, const int32_t *table,
                                uint32_t mask) {
    uint32_t slot = hash_cell((uint64_t)codes[row]) & mask;
    while (table[slot] && table[slot] != row+1) slot = (slot+1) & mask;
    return slot;
}

/* All removals are unique. Fill each hole in its probe chain by moving only
 * entries whose lookup would otherwise hit the hole. Modular distances also
 * handle clusters crossing the last slot. Row moves happen after all erases. */
__declspec(dllexport)
int rg_voxel_erase(float *rows, int64_t *codes, uint32_t *rays, int32_t *table,
                   uint32_t mask, int size, const int32_t *removed, int n,
                   const int32_t *holes, const int32_t *donors, int moves) {
    int end = size-n;
    if (end < 0 || moves > n) return -1;
    for (int i=0; i<n; ++i)
        if ((unsigned)removed[i] >= (unsigned)size) return -1;
    for (int i=0; i<moves; ++i)
        if ((unsigned)holes[i] >= (unsigned)end || donors[i] < end || donors[i] >= size)
            return -1;
    for (int i=0; i<n; ++i) {
        if (i+32<n) __builtin_prefetch(table + (hash_cell(codes[removed[i+32]]) & mask), 1, 0);
        uint32_t hole = find_row(removed[i], codes, table, mask);
        if (!table[hole]) return -1;
        for (uint32_t s=(hole+1)&mask; table[s]; s=(s+1)&mask) {
            uint32_t home = hash_cell(codes[table[s]-1]) & mask;
            if (((s-home)&mask) >= ((s-hole)&mask)) {
                table[hole] = table[s];
                hole = s;
            }
        }
        table[hole] = 0;
    }
    for (int i=0; i<moves; ++i) {
        if (i+32<moves) __builtin_prefetch(table + (hash_cell(codes[donors[i+32]]) & mask), 1, 0);
        int dst=holes[i], src=donors[i];
        uint32_t slot = find_row(src, codes, table, mask);
        if (!table[slot]) return -1;
        table[slot] = dst+1;
        codes[dst] = codes[src];
        __builtin_memcpy(rows+(int64_t)dst*STRIDE, rows+(int64_t)src*STRIDE, STRIDE*sizeof(float));
        if (rays) rays[dst] = rays[src];
    }
    if (rays) __builtin_memset(rays+end, 0, n*sizeof(*rays));
    return 0;
}

static inline void copy_slot(const float *rows, const uint32_t *rays, float *image,
                             uint32_t *sight, int slot, int row) {
    __builtin_memcpy(image+(int64_t)slot*STRIDE, rows+(int64_t)row*STRIDE, STRIDE*sizeof(float));
    if (sight) sight[slot] = rays[row];
}

/* Refresh either a set of changed slots or a whole rebuilt preview. */
__declspec(dllexport)
void rg_voxel_slots(const float *rows, const uint32_t *rays, float *image, uint32_t *sight,
                    const int32_t *slots, const int32_t *ids, int n) {
    for (int i=0; i<n; ++i) {
        if (i+32<n) {
            __builtin_prefetch(rows+(int64_t)ids[i+32]*STRIDE, 0, 1);
            if (sight) __builtin_prefetch(rays+ids[i+32], 0, 1);
        }
        copy_slot(rows, rays, image, sight, slots ? slots[i] : i, ids[i]);
    }
}

/* Algorithm R, using the exact same draws and batch boundaries as NumPy.
 * A null image defers all payload transfers until compaction is complete. */
__declspec(dllexport)
void rg_voxel_sample(const float *rows, const uint32_t *rays, float *image,
                     uint32_t *sight, int32_t *order, int32_t *reverse,
                     int limit, int start, int size, const int32_t *changed,
                     int n, const double *draws) {
    if (start <= limit) {
        for (int i=0; i<limit; ++i) order[i] = reverse[i] = i;
        if (image) {
            __builtin_memcpy(image, rows, (int64_t)limit*STRIDE*sizeof(float));
            if (sight) __builtin_memcpy(sight, rays, limit*sizeof(*rays));
        }
        start = limit;
    } else if (image) {
        for (int i=0; i<n; ++i) {
            int row = changed[i], slot = reverse[row];
            if (slot < limit) copy_slot(rows, rays, image, sight, slot, row);
        }
    }
    for (int i=start; i<size; ++i) {
        int slot = (int)(draws[i-start] * (i+1));
        if (slot >= limit) {
            order[i] = reverse[i] = i;
            continue;
        }
        int old = order[slot];
        if (old >= start) {
            // Only the last winner of a repeated slot displaces a hidden row.
            int superseded = old;
            old = order[superseded];
            order[superseded] = reverse[superseded] = superseded;
        }
        order[i] = old;
        reverse[old] = i;
        order[slot] = i;
        reverse[i] = slot;
        if (image) copy_slot(rows, rays, image, sight, slot, i);
    }
}

/* Each octahedral direction uses two bytes in [1,255]. Code zero is
 * reserved for missing observations. Axes fold toward the positive side. */
static inline void fold_oct(float *x, float *y) {
    float a = (1.0f-__builtin_fabsf(*y)) * (*x < 0 ? -1.0f : 1.0f);
    *y = (1.0f-__builtin_fabsf(*x)) * (*y < 0 ? -1.0f : 1.0f);
    *x = a;
}

static inline uint32_t encode_oct(float x, float y, float z) {
    float n = __builtin_fabsf(x) + __builtin_fabsf(y) + __builtin_fabsf(z);
    if (!(n > 1e-7f) || !__builtin_isfinite(n)) return 0;
    x /= n;
    y /= n;
    if (z < 0) fold_oct(&x, &y);
    /* x and y lie in [-1,1], so a positive truncation implements floor. */
    uint32_t u = (uint32_t)(128.5f + 127.0f*x);
    uint32_t v = (uint32_t)(128.5f + 127.0f*y);
    return u | (v << 8);
}

typedef struct { float x, y, z; } Ray;

static inline Ray decode_oct(uint32_t code) {
    float x = ((int)(code & 255) - 128)/127.0f;
    float y = ((int)(code >> 8) - 128)/127.0f;
    float z = 1.0f - __builtin_fabsf(x) - __builtin_fabsf(y);
    if (z < 0) fold_oct(&x, &y);
    float n = __builtin_sqrtf(x*x + y*y + z*z);
    return (Ray){x/n, y/n, z/n};
}

static inline float dot_oct(Ray a, Ray b) {
    return a.x*b.x + a.y*b.y + a.z*b.z;
}

static inline uint32_t append_ray(uint32_t previous, uint32_t added) {
    uint32_t first = previous & 65535, other = previous >> 16;
    if (!added || added == first || added == other) return previous;
    if (!first) return added;
    if (other) {
        Ray a = decode_oct(first);
        if (dot_oct(a, decode_oct(added)) >= dot_oct(a, decode_oct(other)))
            return previous;
    }
    return first | (added << 16);
}

/* Run only after fusion, so the ray starts at the final weighted position. */
__declspec(dllexport)
void rg_voxel_observe(const float *points, const int32_t *changed, int count,
                      int start, int size, const float *eye, uint32_t *observed) {
    for (int i=0; i<count+(size-start); ++i) {
        int row = i < count ? changed[i] : start + (i-count);
        const float *p = points + (int64_t)row * STRIDE;
        uint32_t code = encode_oct(eye[0]-p[0], eye[1]-p[1], eye[2]-p[2]);
        observed[row] = append_ray(observed[row], code);
    }
}

/* Reuse fuse's stable group order when several old voxels collapse into one.
 * This stays separate from the geometry kernel to preserve its DLL ABI. */
__declspec(dllexport)
void rg_voxel_combine(const uint32_t *prior, const int64_t *keys,
                      const int64_t *order, const int32_t *dest, int count,
                      uint32_t *observed) {
    int group = 0;
    for (int i=0; i<count; ++i) {
        if (i && keys[order[i]] != keys[order[i-1]]) ++group;
        int row = dest[group];
        uint32_t rays = prior[order[i]];
        if (row < 0 || !rays) continue;
        uint32_t merged = append_ray(observed[row], rays & 65535);
        observed[row] = append_ray(merged, rays >> 16);
    }
}

/* Gather the GPU's dirty rows without copying colors or normals. */
__declspec(dllexport)
int rg_voxel_patch(const float *rows, const int32_t *ids, int count, float *dest) {
    for(int i=0;i<count;++i,dest+=5) {
        const float *src=rows+(int64_t)ids[i]*STRIDE;
        __builtin_memcpy(dest,ids+i,sizeof(int32_t));
        dest[1]=src[0]; dest[2]=src[1]; dest[3]=src[2]; dest[4]=src[WEIGHT];
    }
    return count;
}

/* The depth image already excludes holes, edges and unreliable neighbours.
 * Each valid pixel stores the nearest reliable depth in millimetres.
 * Camera vectors in this protocol point down -Z with +Y up. */
__declspec(dllexport)
int rg_voxel_rescan(const float *rows, int count, uint8_t *votes,
                   const float *free_z, int width, int height,
                   const float *camera, const float *sphere, float far_limit) {
    const float *r = camera + 7;
    int conflicts = 0;
    for (int i=0; i<count; ++i, rows+=STRIDE) {
        int previous = votes[i];
        votes[i] = 0;
        if (sphere) {
            float x = rows[0]-sphere[0], y = rows[1]-sphere[1], z = rows[2]-sphere[2];
            if (x*x + y*y + z*z > sphere[3]*sphere[3]) continue;
        }
        float x = rows[0]-camera[4], y = rows[1]-camera[5], z = rows[2]-camera[6];
        float depth = -(x*r[2] + y*r[5] + z*r[8]);
        if (!(depth >= 0.2f && depth <= far_limit)) continue;
        float u = camera[2] + camera[0]*(x*r[0] + y*r[3] + z*r[6])/depth + 0.5f;
        float v = camera[3] - camera[1]*(x*r[1] + y*r[4] + z*r[7])/depth + 0.5f;
        if (!(u >= 1 && u < width-1 && v >= 1 && v < height-1)) continue;
        const float near_mm = free_z[(int64_t)(int)v * width + (int)u];
        if (!(near_mm > 20.f+1019.f*depth)) continue;
        ++conflicts;
        int streak = (previous & 15) + 1;
        int large = near_mm > 55.f+1025.f*depth ? (previous >> 4) + 1 : 0;
        int stable = rows[WEIGHT] >= 3;
        votes[i] = large >= (stable ? 5 : 3) || streak >= (stable ? 12 : 8)
                   ? 255 : (large<<4) | streak;
    }
    return conflicts;
}

/* Fuse the independent snapshot copy and the radius adjustment in one pass. */
__declspec(dllexport)
void rg_voxel_preview(const float *restrict src, float *restrict dest,
                      int count, double gain) {
    for (int i=0; i<count; ++i, src+=STRIDE, dest+=STRIDE) {
        __builtin_memcpy(dest, src, sizeof(float)*STRIDE);
        dest[SIGMA] = (float)(src[SIGMA]*gain);
    }
}

/* C-contiguous int32 work arrays each have space for n entries. We reserve
 * new slots before updating observations. This makes overflow transactional
 * so the caller can rebin and retry without double-counting any samples. */
__declspec(dllexport)
int rg_voxel_fuse(const float *points, const int64_t *keys, const int64_t *order,
                  int n, int size, int capacity, uint32_t mask, float *data,
                  int64_t *codes, int32_t *table, float sigma, int weight_limit,
                  int compactable, int32_t *changed, int32_t *starts,
                  int32_t *indices, int32_t *added_slots, int32_t *out_changed) {
    int added = 0, groups = 0;
    for (int i=0; i<n;) {
        if (i+48<n)
            __builtin_prefetch(table + (hash_cell(keys[order[i+48]]) & mask), 1, 2);
        int64_t key = keys[order[i]];
        uint32_t s = hash_cell((uint64_t)key) & mask;
        while (table[s] && codes[table[s]-1] != key) s = (s+1) & mask;
        int row = table[s]-1;
        if (row < 0 && size+added < capacity) {
            row = size+added;
            added_slots[added++] = (int32_t)s;
            table[s] = row+1;
            codes[row] = key;
        } else if (row < 0 && compactable) {
            for (int j=0; j<added; ++j) table[added_slots[j]] = 0;
            return -1;
        }
        indices[groups] = row;
        starts[groups++] = i;
        do { ++i; } while (i<n && keys[order[i]] == key);
    }
    int updates = 0;
    for (int i=0; i<groups; ++i) {
        int row = indices[i];
        if (row < 0) continue;
        int first = starts[i], end = (i+1<groups) ? starts[i+1] : n;
        float single[STRIDE];
        const float *obs = points + STRIDE*order[first];
        /* NumPy's bincount path multiplies even singleton observations when
         * any point repeats. Mirror this rounding to keep boundary cells
         * identical if the map is later compacted. */
        if (groups < n && (end != first+1 || obs[WEIGHT] != 1.f)) {
            double sums[STRIDE] = {0};
            double total = 0;
            for (int j=first; j<end; ++j) {
                const float *p = points + STRIDE*order[j];
                total += p[WEIGHT];
                for (int k=0; k<STRIDE; ++k) sums[k] += p[k]*p[WEIGHT];
            }
            for (int k=0; k<STRIDE; ++k) single[k] = (float)(sums[k]/total);
            single[WEIGHT] = (float)total;
            obs = single;
        }
        float *dest = data + (int64_t)row*STRIDE;
        float weight = obs[WEIGHT] < weight_limit ? obs[WEIGHT] : weight_limit;
        float radius = obs[SIGMA] < sigma ? sigma : obs[SIGMA];
        if (row < size) {
            float total = dest[WEIGHT]+weight;
            float ratio = weight/total;
            for (int k=0; k<STRIDE; ++k) {
                float value = k == SIGMA ? radius : obs[k];
                dest[k] += (value-dest[k])*ratio;
            }
            dest[WEIGHT] = total < 20 ? total : 20;
            changed[updates++] = row;
        } else {
            for (int k=0; k<STRIDE; ++k) dest[k] = obs[k];
            dest[WEIGHT] = weight;
            dest[SIGMA] = radius;
        }
    }
    *out_changed = updates;
    return size+added;
}
