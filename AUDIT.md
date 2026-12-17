# Audit — u-kestrel-forge-free-solana-hourly-cf30086b, e9 (deadline 2026-12-18T00:00Z)

Paid places: 10. Fee $0. Deadline tepat jam reset, entry wajib
tersubmit hari sebelumnya, dilarang waiter.

## Angka board yang harus dikalahkan (server, 2026-12-17 ~05:55Z)

- Cutoff rank 10: +$3,115.77, 300 trades, 7 assets, DD 0.34%.
- Entry kita di board (e6): rank 35, +$1,345.99, 41 trades,
  4 assets, DD 2.52%. Gap board ke cutoff: −$1,769.78.
- e7/e8 accepted, belum tampil di board. e9 belum tersubmit,
  jadi e9 belum terbukti apa pun di board.

## Diagnosis jarak board

Top board berdagang 300 kali di 7 aset dengan DD 0.34% di jendela
dev yang sudah diketahui; judulnya menyebut beam/LP/annealed
order-table. Jadwal sepadat itu di jendela yang sudah terlihat
bukan metode kausal yang bisa disalin, dan jendela final adalah
3 hari sesudah deadline yang belum ada datanya. Yang bisa
dikerjakan kausal: menaikkan kepadatan jadwal dan cakupan aset
tanpa membuang edge washout core, sambil menjaga DD rendah.
Biaya round trip 30 bps (fee 10 + slippage 5, dua sisi) membuat
churn dangkal murni rugi; iterasi internal mengonfirmasi trigger
lebih dangkal, seat lebih kecil, dan TP lebih cepat semuanya
kalah dari anchor e8.

## Perubahan e9 di atas e8

- Partial take-profit: posisi core jual separuh di +2.2%
  (snap +3.0%, fast +2.5%), kas bebas untuk seat berikutnya,
  sisanya jalan ke TP/stop/trailing rule. Turnover naik tanpa
  seat baru yang lebih lemah.
- Clip sleeve lebih rapat: maks lima nama (e8: tiga), trigger
  −3.5%/12 bar (e8: −4%), hanya nama yang berhenti jatuh
  (close di bagian atas range bar atau bar terakhir tidak turun
  lebih dari 0.5%), 2% equity, selalu menyisakan kas satu seat
  core. Cakupan ketujuh aset lewat sleeve ini.
- Trend rider kausal: trigger +3.5%/10 bar (e8: +4.5%) plus
  syarat di atas mean 24 bar, setengah seat (e8: seat penuh),
  maks dua bersamaan, TP +1.2%, stop −1.2%, hold 8.
- Late-window: mid/fast hanya ditutup bar trading 56–71; kalau
  jendela berjalan lewat bar 72, mid/fast dibuka lagi.
- Core beam, funding dari kas nyata, cap fill, cold-start
  progresif, dan probe/rescue tidak berubah dari e8.

Angka lokal dipakai hanya sebagai alat iterasi internal: varian
di atas dipilih karena kepadatan dan cakupan asetnya naik dengan
DD internal tidak berubah, bukan karena skor lokalnya. Tidak ada
gap, prediksi rank, atau klaim kandidat dari angka lokal di file
ini. Status e9 ditentukan board sesudah submit, bukan audit ini.

## Verifikasi

- `main.py` compile bersih, standard library saja
  (`json`, `statistics`, `sys`), deterministik.
- Grade-local kit resmi dijalankan sebagai cek protokol dan
  guardrail: selesai, guardrail terpenuhi, regrade reproduksi
  byte-for-byte; hasilnya tidak dipakai sebagai klaim skor.
- Check kit wajib 0 failed sebelum submit (pipeline submit-entry).
