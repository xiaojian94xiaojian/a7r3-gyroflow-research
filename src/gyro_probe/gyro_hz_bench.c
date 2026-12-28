/*
 * Sony A7R3 (FW 3.10) — 1 kHz Read-Only /dev/mem Update-Rate Benchmark
 * Measures true hardware update Hz of BNB3 (3-axis gyro), BNB1 (3-axis accel),
 * and the 16-slot Bonobo gyro ring at PA 0x0460C780. Strictly O_RDONLY / PROT_READ.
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

static int16_t rd_be16(const volatile uint8_t *p, uint32_t off) {
    return (int16_t)(((uint16_t)p[off] << 8) | p[off + 1]);
}
static int16_t rd_le16(const volatile uint8_t *p, uint32_t off) {
    return (int16_t)(p[off] | ((uint16_t)p[off + 1] << 8));
}

void _start(void) __attribute__((noreturn));
void _start(void) {
    int fd = (int)sys3(SYS_OPEN, (long)"/dev/mem", O_RDONLY, 0);
    if (fd < 0) { out_str("ERR_OPEN\n"); sys1(SYS_EXIT, 1); for (;;) {} }

    const volatile uint8_t *p_bnb  = (const volatile uint8_t *)(uintptr_t)sys6(SYS_MMAP2, 0, 4096, PROT_READ, MAP_SHARED, fd, 0x040C3u);
    const volatile uint8_t *p_ring = (const volatile uint8_t *)(uintptr_t)sys6(SYS_MMAP2, 0, 4096, PROT_READ, MAP_SHARED, fd, 0x0460Cu);

    const volatile uint8_t *b1 = p_bnb + 0x5F0u;
    const volatile uint8_t *b3 = p_bnb + 0x6F0u;
    const volatile uint8_t *rg = p_ring + 0x780u; /* PA 0x0460C780 */

    struct ts32 t0 = {0, 0};
    sys2(SYS_CLOCK_GETTIME, CLOCK_MONOTONIC, (long)&t0);

    int16_t p_gx = rd_be16(b3, 0x2A), p_gy = rd_be16(b3, 0x2C), p_gz = rd_be16(b3, 0x5C);
    int16_t p_g30 = rd_be16(b3, 0x30), p_g32 = rd_be16(b3, 0x32);
    int16_t p_ax = rd_be16(b1, 0x5A), p_ay = rd_be16(b1, 0x5C), p_az = rd_be16(b1, 0x5E);
    uint16_t p_widx = (uint16_t)rd_le16(rg, 0);
    uint8_t p_b3_all[96];
    for (int j = 0; j < 96; j++) p_b3_all[j] = b3[j];

    uint32_t c_g2a = 0, c_g2c = 0, c_g5c = 0, c_g30 = 0, c_acc = 0, c_ring = 0, c_b3any = 0;
    uint32_t iters = 0;
    uint32_t printed = 0;
    struct ts32 req = {0, 500000}; /* 0.5 ms */

    while (1) {
        uint32_t us = now_us_rel(&t0);
        if (us >= 2000000u) break;
        iters++;

        int16_t gx = rd_be16(b3, 0x2A), gy = rd_be16(b3, 0x2C), gz = rd_be16(b3, 0x5C);
        int16_t g30 = rd_be16(b3, 0x30), g32 = rd_be16(b3, 0x32);
        int16_t ax = rd_be16(b1, 0x5A), ay = rd_be16(b1, 0x5C), az = rd_be16(b1, 0x5E);
        uint16_t widx = (uint16_t)rd_le16(rg, 0);

        int b3chg = 0;
        for (int j = 0; j < 96; j++) {
            uint8_t v = b3[j];
            if (v != p_b3_all[j]) { p_b3_all[j] = v; b3chg = 1; }
        }
        if (b3chg) {
            c_b3any++;
            if (printed < 15) {
                printed++;
                out_str("T="); out_u32(us);
                out_str("us G=("); out_i32(gx); out_str(","); out_i32(gy); out_str(","); out_i32(gz);
                out_str(") G30=("); out_i32(g30); out_str(","); out_i32(g32);
                out_str(") A=("); out_i32(ax); out_str(","); out_i32(ay); out_str(","); out_i32(az);
                out_str(") widx="); out_u32(widx);
                out_str("\n");
            }
        }
        if (gx != p_gx) { c_g2a++; p_gx = gx; }
        if (gy != p_gy) { c_g2c++; p_gy = gy; }
        if (gz != p_gz) { c_g5c++; p_gz = gz; }
        if (g30 != p_g30 || g32 != p_g32) { c_g30++; p_g30 = g30; p_g32 = g32; }
        if (ax != p_ax || ay != p_ay || az != p_az) { c_acc++; p_ax = ax; p_ay = ay; p_az = az; }
        if (widx != p_widx) { c_ring++; p_widx = widx; }

        sys2(SYS_NANOSLEEP, (long)&req, 0);
    }

    uint32_t end_us = now_us_rel(&t0);
    out_str("SUMMARY span_us="); out_u32(end_us);
    out_str(" iters="); out_u32(iters);
    out_str(" b3_any="); out_u32(c_b3any);
    out_str(" g2a="); out_u32(c_g2a);
    out_str(" g2c="); out_u32(c_g2c);
    out_str(" g5c="); out_u32(c_g5c);
    out_str(" g30_32="); out_u32(c_g30);
    out_str(" accel="); out_u32(c_acc);
    out_str(" ring_widx="); out_u32(c_ring);
    out_str("\n");

    /* Dump current ring slot 0..3 */
    out_str("RING0..3 widx="); out_u32(p_widx); out_str(": ");
    for (int s = 0; s < 4; s++) {
        uint32_t off = 8u + (uint32_t)s * 20u;
        out_str("["); out_i32(rd_le16(rg, off)); out_str(",");
        out_i32(rd_le16(rg, off + 2)); out_str(",");
        out_i32(rd_le16(rg, off + 4)); out_str(" exe=");
        out_u32((uint16_t)rd_le16(rg, off + 6)); out_str("] ");
    }
    out_str("\n");

    sys2(SYS_MUNMAP, (long)p_bnb, 4096);
    sys2(SYS_MUNMAP, (long)p_ring, 4096);
    sys1(SYS_CLOSE, fd);
    sys1(SYS_EXIT, 0);
    for (;;) {}
}
