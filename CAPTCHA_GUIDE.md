# Panduan Menangani CAPTCHA

## Apakah ada captcha solver gratis?

**TIDAK ADA solver gratis yang reliable untuk captcha Shopee/TikTok.**

### Alasan:
- Shopee menggunakan **GeeTest slide puzzle** (geser gambar puzzle)
- TikTok menggunakan **Arkose Labs / DataDome** (behavioral + slide + puzzle)
- Kedua captcha ini **bukan teks biasa** yang bisa di-OCR
- Captcha ini mendeteksi gerakan mouse, timing, fingerprint browser — bukan cuma posisi jawaban

### Opsi "gratis" yang TIDAK bekerja:
| Tool | Untuk apa | Kenapa gagal |
|------|-----------|--------------|
| ddddocr | OCR teks captcha | Tidak bisa slide puzzle |
| Buster (audio reCAPTCHA) | Google reCAPTCHA | Shopee/TikTok bukan reCAPTCHA |
| OpenCV template matching | Template matching | Shopee update puzzle tiap minggu |
| AI model lokal (YOLO) | Object detection | Butuh dataset besar, akurasi <50% untuk puzzle baru |

---

## Strategi "gratis" yang PALING EFEKTIF

Strategi terbaik adalah **MENGHINDARI captcha sama sekali**, bukan menyelesaikannya.

### 1. Residential proxy yang bagus (ini WAJIB, bukan opsional)
   - Proxy datacenter pasti kena captcha dalam hitungan menit
   - Pilih provider yang punya IP Indonesia asli (ISP):
     - **Brightdata** (ISP proxies) — terbaik
     - **Oxylabs** — bagus
     - **Soax** (mobile 4G) — paling bagus untuk TikTok
   - Harga mulai $5-15/GB, bisa untuk ribuan request

### 2. Config anti-captcha
   - Sudah built-in di scraper ini: stealth, human-warmup, delay wajar, UA rotation, dll.
   - Pastikan `HEADLESS=false` saat debugging — lihat sendiri apakah captcha muncul
   - Jangan set rate limit lebih agresif dari default

### 3. Jika kena captcha — workflow manual yang efisien:
   Scraper ini sudah otomatis:
   1. ❗ Mendeteksi captcha (iframe + keyword + title)
   2. 📸 Menyimpan screenshot ke `logs/captcha_*.png` (set `SCREENSHOT_ON_ERROR=true`)
   3. 🔔 Mengirim alert ke Discord/Slack webhook
   4. ⏸️ Membuka circuit breaker (otomatis pause 10 menit)
   5. 🔥 Menandai proxy saat ini sebagai "burnt" (tidak dipakai lagi)
   6. 🆕 Request selanjutnya otomatis pilih proxy lain dari pool
   
   Kamu cukup:
   - Tunggu alert di Discord
   - Login ke VPS / buka screenshot
   - Jika IP sudah diblok permanent, ganti/rotasi proxy
   - Call `POST /admin/reset` (via curl / n8n) untuk reset circuit breaker
   - Scraper jalan lagi otomatis

### 4. Manual solve via VNC (jika mau solve sendiri)
   Jika set `HEADLESS=false` dan jalankan browser dengan VNC/noVNC, kamu bisa
   melihat captcha dan menyelesaikannya langsung. Setelah itu scraper lanjut jalan.
   Ini 100% gratis tapi butuh intervensi manual.

---

## Opsi BERBAYAR (jika kamu tidak mau intervensi manual)

| Service | Harga per 1000 solve | Support GeeTest/Arkose |
|---------|---------------------|------------------------|
| **Capsolver** | $2-4 | Ya (GeeTest, Arkose, reCAPTCHA) |
| **2Captcha** | $3 | Ya |
| **CapMonster** | $2 | Ya |
| **Anti-Captcha** | $3 | Ya |

Budget $10-30/bulan cukup untuk ribuan captcha.

> **Catatan:** Bahkan dengan solver berbayar, akurasi GeeTest/Arkose tidak 100%.
> Solver terbaik adalah **menghindari captcha dengan proxy bagus + perilaku manusiawi**.

---

## Endpoint admin yang tersedia

| Endpoint | Fungsi |
|----------|--------|
| `POST /admin/reset` | Reset circuit breaker + daftar proxy burnt. Param: `platform` (opsional, default semua), `clear_burnt_proxies=true`, `reset_circuits=true` |
| `POST /admin/playwright/restart` | Restart browser Playwright (berguna jika browser error/nyangkut) |
| `GET /metrics` | Lihat status realtime: success rate, captcha count, block count, circuit breaker status per platform |

Contoh:
```bash
curl -X POST -H "X-API-Key: yourkey" \
     "http://server:3000/admin/reset?platform=shopee&clear_burnt_proxies=true&reset_circuits=true"
```

---

## Cek kenapa kamu kena captcha

Jika selalu kena captcha, cek urutan ini:
1. **Apakah pakai proxy?** Jika tidak — itu masalahnya. Pakai residential proxy.
2. **Apakah proxy residential atau datacenter?** Datacenter proxy tetap ketahuan.
3. **Sudah install playwright-stealth?** `pip install playwright-stealth`
4. **Sudah set HEADLESS=false?** Coba dengan browser terlihat apakah captcha memang muncul.
5. **Sudah atur delay yang cukup?** Jangan turunkan rate limit di bawah 3-5 detik.
6. **IP server sebelumnya pernah dipakai untuk scraping?** Bisa jadi IP sudah di-blacklist permanen, ganti IP.
