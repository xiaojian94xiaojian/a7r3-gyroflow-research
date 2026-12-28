/*
 * Sony A7R3 (ILCE-7RM3 FW 3.10) — Standalone Read-Only 60Hz+ 3-Axis Gyro & IBIS Ring Probe
 *
 * Strictly read-only (O_RDONLY on /dev/mem, PROT_READ only, zero writes to camera RAM/Flash).
 * Reads the verified Bonobo 16-slot 3-axis gyro ring at PA 0x0460C780 (written by av-cam 0x63867f48
 * from BNB3 +0x2A/+0x2C/+0x5C), plus BNB0..BNB3 +0x30/+0x32, IBIS Hall pos, and BNB1 3-axis accel.
 *
 * Auto-triggers when the camera is picked up / moved (|delta accel| > 2500) OR G0 idx0 changes,
 * waits 2.0s, then drains every new gyro ring sample for 15.0 seconds into /tmp_bt/gyro_live.txt.
 */

#include <stdint.h>
#include <stddef.h>

#define SYS_EXIT          1
#define SYS_WRITE         4
#define SYS_OPEN          5
#define SYS_CLOSE         6
#define SYS_MUNMAP        91
#define SYS_NANOSLEEP     162
#define SYS_MMAP2         192
#define SYS_CLOCK_GETTIME 263

#define O_RDONLY          0
#define PROT_READ         1
#define MAP_SHARED        1
#define CLOCK_MONOTONIC   1

/* Verified A7R3 FW 3.10 physical addresses (PA = VA - 0x60000000) */
#define PA_BONOBO_PAGE    0x040C3000u
#define OFF_BNB0          0x570u
#define OFF_BNB1          0x5F0u
#define OFF_BNB2          0x670u
#define OFF_BNB3          0x6F0u

#define PA_RING_PAGE      0x0460C000u
#define OFF_GYRO_RING     0x780u        /* PA 0x0460C780: u16 widx; +8: 16 x 20B slots */

#define PA_GINV01_PAGE    0x040E1000u
#define OFF_GINV0         0x530u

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
static long sys6(long nr, long a1, long a2, long a3, long a4, long a5, long a6) {
    register long r7 __asm__("r7") = nr;
    register long r0 __asm__("r0") = a1;
    register long r1 __asm__("r1") = a2;
    register long r2 __asm__("r2") = a3;
    register long r3 __asm__("r3") = a4;
    register long r4 __asm__("r4") = a5;
    register long r5 __asm__("r5") = a6;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory");
    return r0;
}

static void out_buf(const char *s, size_t n) { (void)sys3(SYS_WRITE, 1, (long)s, (long)n); }
static void out_str(const char *s) { size_t n = 0; while (s[n]) n++; out_buf(s, n); }

static void out_u32(uint32_t v) {
    char b[12]; int k = 0;
    if (v == 0) { out_buf("0", 1); return; }
    while (v) {
        uint32_t q = 0, r = v;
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
    for (int i = 0; i < k / 2; i++) { char t = b[i]; b[i] = b[k - 1 - i]; b[k - 1 - i] = t; }
    out_buf(b, (size_t)k);
}
static void out_i32(int32_t v) {
    if (v < 0) { out_buf("-", 1); out_u32((uint32_t)(-v)); }
    else { out_u32((uint32_t)v); }
}

static uint32_t now_us_rel(struct ts32 *t0) {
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

static void sleep_ms(uint32_t ms) {
    struct ts32 req;
    req.sec = 0;
    while (ms >= 1000u) { req.sec++; ms -= 1000u; }
    req.nsec = (int32_t)(ms * 1000000u);
    sys2(SYS_NANOSLEEP, (long)&req, 0);
}

static int16_t rd_be16(const volatile uint8_t *p, uint32_t off) {
    return (int16_t)(((uint16_t)p[off] << 8) | p[off + 1]);
}
static int16_t rd_le16(const volatile uint8_t *p, uint32_t off) {
    return (int16_t)(p[off] | ((uint16_t)p[off + 1] << 8));
}

static const volatile uint8_t *map_ro(int fd, uint32_t page_pa) {
    long p = sys6(SYS_MMAP2, 0, 4096, PROT_READ, MAP_SHARED, fd, (long)(page_pa >> 12));
    if (p < 0 && p > -4096) return (const volatile uint8_t *)0;
    return (const volatile uint8_t *)(uintptr_t)p;
}

void _start(void) __attribute__((noreturn));
void _start(void) {
    out_str("PROBE_ARMED_EXE_RING60\n");

    int fd = (int)sys3(SYS_OPEN, (long)"/dev/mem", O_RDONLY, 0);
    if (fd < 0) { out_str("ERR_OPEN_DEVMEM\n"); sys1(SYS_EXIT, 1); for (;;) {} }

    const volatile uint8_t *p_bnb  = map_ro(fd, PA_BONOBO_PAGE);
    const volatile uint8_t *p_ring = map_ro(fd, PA_RING_PAGE);
    if (!p_bnb || !p_ring) {
        out_str("ERR_MMAP\n"); sys1(SYS_CLOSE, fd); sys1(SYS_EXIT, 2); for (;;) {}
    }

    const volatile uint8_t *b0 = p_bnb + OFF_BNB0;
    const volatile uint8_t *b1 = p_bnb + OFF_BNB1;
    const volatile uint8_t *b2 = p_bnb + OFF_BNB2;
    const volatile uint8_t *b3 = p_bnb + OFF_BNB3;
    const volatile uint8_t *rg = p_ring + OFF_GYRO_RING;

    out_str("PROBE_WAITING_LIVEVIEW_EXE\n");
    int trig = 0;
    for (int w = 0; w < 3000; w++) { /* up to 300s (5 min) */
        sleep_ms(100u);
        uint16_t cur_w = (uint16_t)rd_le16(rg, 0) & 0xFu;
        uint16_t cur_exe = (uint16_t)rd_le16(rg, 8u + (uint32_t)cur_w * 20u + 6u);
        if (cur_exe != 0u) { trig = 1; break; }
    }
    if (trig == 1) {
        out_str("PROBE_TRIGGERED_EXE_LIVEVIEW\n");
        sleep_ms(3000u);
    } else {
        out_str("PROBE_WAIT_TIMEOUT\n");
    }

    out_str("CSV_HEADER:t_us,widx,gx,gy,gz,exe,b3_30,b3_32,b0_30,b1_30,b2_30,posP,posY,raw0c,raw0e,ax,ay,az\n");

    struct ts32 t0 = {0, 0};
    sys2(SYS_CLOCK_GETTIME, CLOCK_MONOTONIC, (long)&t0);
    uint16_t last_w = (uint16_t)rd_le16(rg, 0) & 0xFu;

    while (1) {
        uint32_t us = now_us_rel(&t0);
        if (us >= 25000000u) break; /* 25 seconds @ 60 Hz = ~1500 samples */

        uint16_t cur_w = (uint16_t)rd_le16(rg, 0) & 0xFu;
        if (cur_w != last_w) {
            uint16_t steps = (uint16_t)((cur_w - last_w) & 0xFu);
            for (uint16_t k = 1; k <= steps; k++) {
                uint16_t slot = (uint16_t)((last_w + k) & 0xFu);
                uint32_t off = 8u + (uint32_t)slot * 20u;
                int16_t gx  = rd_le16(rg, off);
                int16_t gy  = rd_le16(rg, off + 2u);
                int16_t gz  = rd_le16(rg, off + 4u);
                uint16_t ex = (uint16_t)rd_le16(rg, off + 6u);

                out_str("R,"); out_u32(us);
                out_str(","); out_u32(slot);
                out_str(","); out_i32(gx);
                out_str(","); out_i32(gy);
                out_str(","); out_i32(gz);
                out_str(","); out_u32(ex);
                out_str(","); out_i32(rd_be16(b3, 0x30));
                out_str(","); out_i32(rd_be16(b3, 0x32));
                out_str(","); out_i32(rd_be16(b0, 0x30));
                out_str(","); out_i32(rd_be16(b1, 0x30));
                out_str(","); out_i32(rd_be16(b2, 0x30));
                out_str(","); out_i32(rd_be16(b3, 0x18));
                out_str(","); out_i32(rd_be16(b3, 0x1A));
                out_str(","); out_i32(rd_be16(b3, 0x0C));
                out_str(","); out_i32(rd_be16(b3, 0x0E));
                out_str(","); out_i32(rd_be16(b1, 0x5A));
                out_str(","); out_i32(rd_be16(b1, 0x5C));
                out_str(","); out_i32(rd_be16(b1, 0x5E));
                out_str("\n");
            }
            last_w = cur_w;
        }
        sleep_ms(10u);
    }

    sys2(SYS_MUNMAP, (long)p_bnb, 4096);
    sys2(SYS_MUNMAP, (long)p_ring, 4096);
    sys1(SYS_CLOSE, fd);
    out_str("PROBE_DONE\n");
    sys1(SYS_EXIT, 0);
    for (;;) {}
}
