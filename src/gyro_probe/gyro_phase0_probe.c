/*
 * Sony A7R3 (ILCE-7RM3 FW 3.10) — Phase 0 Read-Only Calibration Probe (pread64)
 *
 * Strictly zero Flash writes, zero O_SYNC mmap2 (uses linear cached pread64 on /dev/mem
 * to guarantee cache-coherent RTOS reads per phys_mem_access_prot @ 0x60118238).
 *
 * Supports 2 modes selected via argv[1]:
 *   1) "rate" (Experiment B):
 *      2.0 s high-rate (~1 kHz) pread64 benchmark measuring true hardware update Hz
 *      of BNB3 gyro/fine/Hall, BNB1 accel, PA 0x0460C780 ring widx, and PA 0x046117AE flen.
 *   2) "capture" [seconds] (Experiments A & C, default 20 s):
 *      Waits until live-view / Bonobo ring is active (or immediately if already live),
 *      then logs every new 60 Hz ring slot with synchronized:
 *        t_us, widx, gx, gy, gz, gx_f, gy_f, hall_p, hall_y, ax, ay, az,
 *        flen_01mm, ibis_movie, mov_size, eff_apsc, b3_14, b3_16, b3_1c, b3_1e
 *      (also captures extra BNB3 words +0x14/+0x16/+0x1C/+0x1E to hunt Roll Hall).
 */

#include <stdint.h>
#include <stddef.h>

#define SYS_EXIT          1
#define SYS_WRITE         4
#define SYS_OPEN          5
#define SYS_CLOSE         6
#define SYS_NANOSLEEP     162
#define SYS_PREAD64       180
#define SYS_CLOCK_GETTIME 263

#define O_RDONLY          0
#define CLOCK_MONOTONIC   1

/* Verified A7R3 FW 3.10 physical addresses */
#define PA_BNB1           0x040C35F0u  /* +0x5A/5C/5E: BE s16 3-axis accel */
#define PA_BNB3           0x040C36F0u  /* +0x0C/0E fine, +0x18/1A Hall P/Y, +0x2A/2C/5C gyro */
#define PA_CAM_CTX        0x045F7FF0u  /* +0x20 mov_size, +0x24 frate, +0x1E4 eff_apsc, +0x820 ibis */
#define PA_GYRO_RING      0x0460C780u  /* u16 widx; +8: 16 x 20B slots */
#define PA_FLEN_01MM      0x046117AEu  /* u16 LE live focal length in 0.1 mm */
#define PA_LENS_STR       0x04655C81u  /* NUL-terminated live EXIF LensModel */

struct ts32 { int32_t sec; int32_t nsec; };

static long sys1(long nr, long a1) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a1;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7) : "memory");
    return r0;
}
static long sys2(long nr, long a1, long a2) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a1;
    register long r1 __asm__("r1") = a2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1) : "memory");
    return r0;
}
static long sys3(long nr, long a1, long a2, long a3) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a1;
    register long r1 __asm__("r1") = a2;
    register long r2 __asm__("r2") = a3;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory");
    return r0;
}
/* ARM EABI pread64(fd, buf, count, pad=0, off_lo, off_hi) */
static long sys_pread64(int fd, void *buf, uint32_t count, uint32_t off_lo) {
    register long r7 __asm__("r7") = SYS_PREAD64;
    register long r0 __asm__("r0") = (long)fd;
    register long r1 __asm__("r1") = (long)buf;
    register long r2 __asm__("r2") = (long)count;
    register long r3 __asm__("r3") = 0;
    register long r4 __asm__("r4") = (long)off_lo;
    register long r5 __asm__("r5") = 0;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory");
    return r0;
}

static char g_obuf[4096];
static uint32_t g_olen = 0u;

static void out_flush(void) {
    if (g_olen) {
        (void)sys3(SYS_WRITE, 1, (long)g_obuf, (long)g_olen);
        g_olen = 0u;
    }
}
static void out_buf(const char *s, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if (g_olen >= sizeof(g_obuf)) out_flush();
        g_obuf[g_olen++] = s[i];
    }
}
static void out_str(const char *s) {
    size_t n = 0;
    while (s[n]) n++;
    out_buf(s, n);
}
static void out_u32(uint32_t v) {
    char b[12];
    int k = 0;
    if (v == 0u) { out_buf("0", 1); return; }
    while (v) {
        uint32_t q = 0u, r = v;
        while (r >= 1000000000u) { r -= 1000000000u; q += 100000000u; }
        while (r >= 100000000u)  { r -= 100000000u;  q += 10000000u;  }
        while (r >= 10000000u)   { r -= 10000000u;   q += 1000000u;   }
        while (r >= 1000000u)    { r -= 1000000u;    q += 100000u;    }
        while (r >= 100000u)     { r -= 100000u;     q += 10000u;     }
        while (r >= 10000u)      { r -= 10000u;      q += 1000u;      }
        while (r >= 1000u)       { r -= 1000u;       q += 100u;       }
        while (r >= 100u)        { r -= 100u;        q += 10u;        }
        while (r >= 10u)         { r -= 10u;         q += 1u;         }
        b[k++] = (char)('0' + r);
        v = q;
    }
    for (int i = 0; i < k / 2; i++) {
        char t = b[i]; b[i] = b[k - 1 - i]; b[k - 1 - i] = t;
    }
    out_buf(b, (size_t)k);
}
static void out_i32(int32_t v) {
    if (v < 0) {
        out_buf("-", 1);
        out_u32((uint32_t)(-(int64_t)v));
    } else {
        out_u32((uint32_t)v);
    }
}

static uint32_t now_us_rel(const struct ts32 *t0) {
    struct ts32 ts = {0, 0};
    sys2(SYS_CLOCK_GETTIME, CLOCK_MONOTONIC, (long)&ts);
    int32_t ds = ts.sec - t0->sec;
    int32_t dn = ts.nsec - t0->nsec;
    if (dn < 0) { ds--; dn += 1000000000; }
    uint32_t us = (uint32_t)ds * 1000000u;
    uint32_t r = (uint32_t)dn;
    while (r >= 100000000u) { r -= 100000000u; us += 100000u; }
    while (r >= 10000000u)  { r -= 10000000u;  us += 10000u;  }
    while (r >= 1000000u)   { r -= 1000000u;   us += 1000u;   }
    while (r >= 100000u)    { r -= 100000u;    us += 100u;    }
    while (r >= 10000u)     { r -= 10000u;     us += 10u;     }
    while (r >= 1000u)      { r -= 1000u;      us += 1u;      }
    return us;
}

static void sleep_us(uint32_t us) {
    struct ts32 req;
    req.sec = 0;
    while (us >= 1000000u) { req.sec++; us -= 1000000u; }
    req.nsec = (int32_t)(us * 1000u);
    sys2(SYS_NANOSLEEP, (long)&req, 0);
}

static int16_t rd_be16(const uint8_t *p, uint32_t off) {
    return (int16_t)(((uint16_t)p[off] << 8) | (uint16_t)p[off + 1u]);
}
static uint16_t rd_be_u16(const uint8_t *p, uint32_t off) {
    return (uint16_t)(((uint16_t)p[off] << 8) | (uint16_t)p[off + 1u]);
}
static int16_t rd_le16(const uint8_t *p, uint32_t off) {
    return (int16_t)((uint16_t)p[off] | ((uint16_t)p[off + 1u] << 8));
}
static uint32_t rd_le32(const uint8_t *p, uint32_t off) {
    return (uint32_t)p[off] |
           ((uint32_t)p[off + 1u] << 8) |
           ((uint32_t)p[off + 2u] << 16) |
           ((uint32_t)p[off + 3u] << 24);
}
static int16_t hall_norm(uint16_t be_u16) {
    return (int16_t)((int32_t)be_u16 - 32768);
}

static int str_eq(const char *a, const char *b) {
    while (*a && *b) {
        if (*a != *b) return 0;
        a++; b++;
    }
    return *a == *b;
}

static uint32_t parse_u32(const char *s, uint32_t def) {
    if (!s || !s[0]) return def;
    uint32_t v = 0u;
    for (int i = 0; s[i]; i++) {
        if (s[i] < '0' || s[i] > '9') return def;
        v = v * 10u + (uint32_t)(s[i] - '0');
    }
    return v ? v : def;
}

static void run_rate_bench(int fd) {
    uint8_t b1[96], b3[96], rg[328], fl[2];
    if (sys_pread64(fd, b1, sizeof(b1), PA_BNB1) != (long)sizeof(b1) ||
        sys_pread64(fd, b3, sizeof(b3), PA_BNB3) != (long)sizeof(b3) ||
        sys_pread64(fd, rg, 8u, PA_GYRO_RING) != 8L ||
        sys_pread64(fd, fl, 2u, PA_FLEN_01MM) != 2L) {
        out_str("ERR_PREAD64_INIT\n");
        out_flush();
        return;
    }

    int16_t p_gx = rd_be16(b3, 0x2A), p_gy = rd_be16(b3, 0x2C), p_gz = rd_be16(b3, 0x5C);
    int16_t p_gf = rd_be16(b3, 0x0C), p_gfy = rd_be16(b3, 0x0E);
    uint16_t p_hp = rd_be_u16(b3, 0x18), p_hy = rd_be_u16(b3, 0x1A);
    int16_t p_ax = rd_be16(b1, 0x5A), p_ay = rd_be16(b1, 0x5C), p_az = rd_be16(b1, 0x5E);
    uint16_t p_widx = (uint16_t)rd_le16(rg, 0);
    uint16_t p_fl = (uint16_t)rd_le16(fl, 0);

    uint32_t c_gyro = 0, c_fine = 0, c_hall = 0, c_acc = 0, c_widx = 0, c_fl = 0, iters = 0;
    uint32_t last_widx_us = 0, last_gyro_us = 0, min_gyro_dt = 0xFFFFFFFFu, min_fine_dt = 0xFFFFFFFFu;
    uint32_t last_fine_us = 0;

    struct ts32 t0 = {0, 0};
    sys2(SYS_CLOCK_GETTIME, CLOCK_MONOTONIC, (long)&t0);

    out_str("PHASE0_RATE_START\n");
    out_flush();

    while (1) {
        uint32_t us = now_us_rel(&t0);
        if (us >= 2000000u) break;
        iters++;

        (void)sys_pread64(fd, b3, sizeof(b3), PA_BNB3);
        (void)sys_pread64(fd, b1, sizeof(b1), PA_BNB1);
        (void)sys_pread64(fd, rg, 8u, PA_GYRO_RING);
        (void)sys_pread64(fd, fl, 2u, PA_FLEN_01MM);

        int16_t gx = rd_be16(b3, 0x2A), gy = rd_be16(b3, 0x2C), gz = rd_be16(b3, 0x5C);
        int16_t gf = rd_be16(b3, 0x0C), gfy = rd_be16(b3, 0x0E);
        uint16_t hp = rd_be_u16(b3, 0x18), hy = rd_be_u16(b3, 0x1A);
        int16_t ax = rd_be16(b1, 0x5A), ay = rd_be16(b1, 0x5C), az = rd_be16(b1, 0x5E);
        uint16_t widx = (uint16_t)rd_le16(rg, 0);
        uint16_t flv = (uint16_t)rd_le16(fl, 0);

        if (gx != p_gx || gy != p_gy || gz != p_gz) {
            if (last_gyro_us && (us - last_gyro_us) < min_gyro_dt) min_gyro_dt = us - last_gyro_us;
            last_gyro_us = us;
            c_gyro++;
            p_gx = gx; p_gy = gy; p_gz = gz;
        }
        if (gf != p_gf || gfy != p_gfy) {
            if (last_fine_us && (us - last_fine_us) < min_fine_dt) min_fine_dt = us - last_fine_us;
            last_fine_us = us;
            c_fine++;
            p_gf = gf; p_gfy = gfy;
        }
        if (hp != p_hp || hy != p_hy) { c_hall++; p_hp = hp; p_hy = hy; }
        if (ax != p_ax || ay != p_ay || az != p_az) { c_acc++; p_ax = ax; p_ay = ay; p_az = az; }
        if (widx != p_widx) {
            if (c_widx < 10u) {
                out_str("WIDX_EDGE t_us="); out_u32(us);
                out_str(" dt_us="); out_u32(last_widx_us ? (us - last_widx_us) : 0u);
                out_str(" widx="); out_u32(widx);
                out_str(" b3_g=("); out_i32(gx); out_str(","); out_i32(gy); out_str(","); out_i32(gz);
                out_str(") fine=("); out_i32(gf); out_str(","); out_i32(gfy);
                out_str(") hall=("); out_i32(hall_norm(hp)); out_str(","); out_i32(hall_norm(hy));
                out_str(")\n");
            }
            last_widx_us = us;
            c_widx++;
            p_widx = widx;
        }
        if (flv != p_fl) { c_fl++; p_fl = flv; }

        sleep_us(500u);
    }

    uint32_t end_us = now_us_rel(&t0);
    out_str("RATE_SUMMARY span_us="); out_u32(end_us);
    out_str(" iters="); out_u32(iters);
    out_str(" gyro_chg="); out_u32(c_gyro);
    out_str(" min_gyro_dt="); out_u32(min_gyro_dt == 0xFFFFFFFFu ? 0u : min_gyro_dt);
    out_str(" fine_chg="); out_u32(c_fine);
    out_str(" min_fine_dt="); out_u32(min_fine_dt == 0xFFFFFFFFu ? 0u : min_fine_dt);
    out_str(" hall_chg="); out_u32(c_hall);
    out_str(" accel_chg="); out_u32(c_acc);
    out_str(" widx_chg="); out_u32(c_widx);
    out_str(" flen_chg="); out_u32(c_fl);
    out_str("\n");
    out_flush();
}

static void run_capture(int fd, uint32_t duration_s, int wait_mode) {
    uint8_t b1[96], b3[96], rg[328], fl[2], lens[48], lpkt[32];
    uint8_t ctx_head[40], ctx_apsc[4], ctx_ss[4];

    if (sys_pread64(fd, lens, sizeof(lens), PA_LENS_STR) != (long)sizeof(lens)) {
        lens[0] = '\0';
    }
    lens[47] = '\0';
    for (int i = 0; i < 47; i++) {
        if (lens[i] == '\0') break;
        if (lens[i] < 0x20 || lens[i] > 0x7E) lens[i] = '?';
    }

    out_str("PHASE0_CAPTURE_ARMED duration_s="); out_u32(duration_s);
    out_str(" wait_mode="); out_u32((uint32_t)wait_mode);
    out_str(" lens="); out_str((const char *)lens);
    out_str("\n");
    out_flush();

    if (wait_mode == 1 || wait_mode == 2) {
        /* 3s grace so USB shell command exits cleanly before sampling baseline */
        sleep_us(3000000u);
        uint16_t init_fl = 0u;
        int16_t init_ax = 0, init_ay = 0, init_az = 0;
        if (sys_pread64(fd, fl, 2u, PA_FLEN_01MM) == 2L) init_fl = (uint16_t)rd_le16(fl, 0);
        if (sys_pread64(fd, b1, sizeof(b1), PA_BNB1) == (long)sizeof(b1)) {
            init_ax = rd_be16(b1, 0x5A); init_ay = rd_be16(b1, 0x5C); init_az = rd_be16(b1, 0x5E);
        }
        out_str("WAITING_TRIGGER init_fl="); out_u32(init_fl); out_str("\n");
        out_flush();
        for (int w = 0; w < 3600; w++) { /* up to 180s @ 50 ms */
            sleep_us(50000u);
            if (sys_pread64(fd, fl, 2u, PA_FLEN_01MM) == 2L) {
                uint16_t cfl = (uint16_t)rd_le16(fl, 0);
                int32_t dfl = (int32_t)cfl - (int32_t)init_fl;
                if (dfl < 0) dfl = -dfl;
                if (dfl >= 2) {
                    out_str("TRIGGERED_ZOOM fl="); out_u32(cfl); out_str("\n");
                    out_flush();
                    break;
                }
            }
            if (wait_mode == 1 && sys_pread64(fd, b1, sizeof(b1), PA_BNB1) == (long)sizeof(b1)) {
                int32_t da = (int32_t)rd_be16(b1, 0x5A) - (int32_t)init_ax;
                int32_t db = (int32_t)rd_be16(b1, 0x5C) - (int32_t)init_ay;
                int32_t dc = (int32_t)rd_be16(b1, 0x5E) - (int32_t)init_az;
                if (da < 0) da = -da;
                if (db < 0) db = -db;
                if (dc < 0) dc = -dc;
                if (da + db + dc > 2500) {
                    out_str("TRIGGERED_MOTION\n");
                    out_flush();
                    sleep_us(1500000u);
                    break;
                }
            }
        }
    }

    out_str("CSV_HEADER:t_us,widx,gx,gy,gz,gx_f,gy_f,hall_p,hall_y,ax,ay,az,flen_01mm,ibis,mov_size,apsc,slot_fl,lpkt_0,lpkt_2,lpkt_4\n");
    out_flush();

    struct ts32 t0 = {0, 0};
    sys2(SYS_CLOCK_GETTIME, CLOCK_MONOTONIC, (long)&t0);

    uint16_t last_w = 0u;
    if (sys_pread64(fd, rg, sizeof(rg), PA_GYRO_RING) == (long)sizeof(rg)) {
        last_w = (uint16_t)rd_le16(rg, 0) & 0xFu;
    }

    uint32_t max_us = duration_s * 1000000u;
    uint32_t count = 0u;

    while (1) {
        uint32_t us = now_us_rel(&t0);
        if (us >= max_us) break;

        if (sys_pread64(fd, rg, sizeof(rg), PA_GYRO_RING) != (long)sizeof(rg)) {
            sleep_us(5000u);
            continue;
        }
        uint16_t cur_w = (uint16_t)rd_le16(rg, 0) & 0xFu;
        if (cur_w != last_w) {
            (void)sys_pread64(fd, b3, sizeof(b3), PA_BNB3);
            (void)sys_pread64(fd, b1, sizeof(b1), PA_BNB1);
            (void)sys_pread64(fd, fl, 2u, PA_FLEN_01MM);
            (void)sys_pread64(fd, lpkt, sizeof(lpkt), 0x046117BEu);
            (void)sys_pread64(fd, ctx_head, sizeof(ctx_head), PA_CAM_CTX);
            (void)sys_pread64(fd, ctx_apsc, 4u, PA_CAM_CTX + 0x1E4u);
            (void)sys_pread64(fd, ctx_ss, 4u, PA_CAM_CTX + 0x820u);

            int16_t gx_f = rd_be16(b3, 0x0C);
            int16_t gy_f = rd_be16(b3, 0x0E);
            int16_t hp   = hall_norm(rd_be_u16(b3, 0x18));
            int16_t hy   = hall_norm(rd_be_u16(b3, 0x1A));
            uint16_t lp0 = (uint16_t)rd_le16(lpkt, 0u);
            uint16_t lp2 = (uint16_t)rd_le16(lpkt, 2u);
            uint16_t lp4 = (uint16_t)rd_le16(lpkt, 4u);
            int16_t ax   = rd_be16(b1, 0x5A);
            int16_t ay   = rd_be16(b1, 0x5C);
            int16_t az   = rd_be16(b1, 0x5E);
            uint16_t flv = (uint16_t)rd_le16(fl, 0);
            uint32_t mov_sz = rd_le32(ctx_head, 0x20u);
            uint32_t apsc   = rd_le32(ctx_apsc, 0u);
            uint32_t ibis   = rd_le32(ctx_ss, 0u);

            uint16_t steps = (uint16_t)((cur_w - last_w) & 0xFu);
            for (uint16_t k = 1u; k <= steps; k++) {
                uint16_t slot = (uint16_t)((last_w + k) & 0xFu);
                uint32_t off = 8u + (uint32_t)slot * 20u;
                int16_t gx = rd_le16(rg, off);
                int16_t gy = rd_le16(rg, off + 2u);
                int16_t gz = rd_le16(rg, off + 4u);
                uint16_t sfl = (uint16_t)rd_le16(rg, off + 6u);

                out_str("R,"); out_u32(us);
                out_str(","); out_u32(slot);
                out_str(","); out_i32(gx);
                out_str(","); out_i32(gy);
                out_str(","); out_i32(gz);
                out_str(","); out_i32(gx_f);
                out_str(","); out_i32(gy_f);
                out_str(","); out_i32(hp);
                out_str(","); out_i32(hy);
                out_str(","); out_i32(ax);
                out_str(","); out_i32(ay);
                out_str(","); out_i32(az);
                out_str(","); out_u32(flv);
                out_str(","); out_u32(ibis);
                out_str(","); out_u32(mov_sz);
                out_str(","); out_u32(apsc);
                out_str(","); out_u32(sfl);
                out_str(","); out_u32(lp0);
                out_str(","); out_u32(lp2);
                out_str(","); out_u32(lp4);
                out_str("\n");
                count++;
            }
            last_w = cur_w;
        }
        sleep_us(4000u);
    }

    out_str("PHASE0_CAPTURE_DONE samples="); out_u32(count); out_str("\n");
    out_flush();
}

__attribute__((used)) static void entry_main(int argc, char **argv) {
    int fd = (int)sys3(SYS_OPEN, (long)"/dev/mem", O_RDONLY, 0);
    if (fd < 0) {
        out_str("ERR_OPEN_DEVMEM\n");
        out_flush();
        sys1(SYS_EXIT, 1);
    }

    if (argc >= 2 && str_eq(argv[1], "rate")) {
        run_rate_bench(fd);
    } else if (argc >= 2 && str_eq(argv[1], "capture_wait")) {
        uint32_t dur = (argc >= 3) ? parse_u32(argv[2], 20u) : 20u;
        run_capture(fd, dur, 1);
    } else if (argc >= 2 && str_eq(argv[1], "capture_zoom")) {
        uint32_t dur = (argc >= 3) ? parse_u32(argv[2], 20u) : 20u;
        run_capture(fd, dur, 2);
    } else {
        uint32_t dur = (argc >= 3) ? parse_u32(argv[2], 20u) : 20u;
        run_capture(fd, dur, 0);
    }

    sys1(SYS_CLOSE, fd);
    sys1(SYS_EXIT, 0);
}

/* Linux ARM EABI _start: sp -> [argc, argv[0], argv[1], ...] */
void _start(void) __attribute__((naked, noreturn));
void _start(void) {
    __asm__ volatile(
        "ldr r0, [sp, #0]\n"
        "add r1, sp, #4\n"
        "bic sp, sp, #7\n"
        "bl  entry_main\n"
        "mov r0, #0\n"
        "mov r7, #1\n"
        "svc #0\n"
    );
}
