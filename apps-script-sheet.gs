/**
 * Jembatan pembuat Google Sheet baru untuk form pendaftaran TMT (BLKI).
 *
 * Service account tidak bisa membuat file di Drive (kuotanya nol), jadi pembuatan
 * Sheet dikerjakan script ini. Script berjalan sebagai AKUN ANDA, jadi Sheet dibuat
 * di Drive Anda dan memakai kuota Drive Anda. Setelah dibuat, service account
 * diberi akses Editor supaya form bisa menulis baris ke dalamnya.
 *
 * Cara pasang (sekali saja):
 *   1. Buka script.google.com > New project. Hapus isi awal, tempel seluruh isi
 *      file ini, lalu Save.
 *   2. Pilih fungsi "siapkan" di toolbar dan klik Run. Izinkan akses Drive dan Sheets.
 *   3. Deploy > New deployment > pilih Web app. Execute as: "Me".
 *      Who has access: "Anyone". Deploy, lalu salin "Web app URL" (berakhiran /exec).
 *   4. Project Settings > Script properties: salin nilai RAHASIA ke env var
 *      SHEET_RAHASIA di Render. Web app URL dari langkah 3 masuk ke SHEET_SCRIPT_URL.
 *
 * Cara memperbarui (kalau sudah pernah dipasang):
 *   Ganti isi script dengan file ini, Save, lalu Deploy > Manage deployments >
 *   ikon pensil > Version: New version > Deploy. URL Web app tetap sama dan RAHASIA
 *   tidak berubah, jadi env var di Render tidak perlu diubah.
 *
 * Aksi yang diterima (POST dengan JSON; field "rahasia" wajib dan harus sama dengan RAHASIA):
 *   cek         tes saja, tidak membuat apa pun
 *   buat_sheet  judul (string) dan editor (email service account)
 *   bagi        sid (ID sheet) dan email (Gmail yang diberi akses); peran "edit" (default) atau "lihat"
 */

/**
 * Jalankan SEKALI dari editor (tombol Run). Membuat kunci RAHASIA acak di Script
 * Properties kalau belum ada. Kunci tidak ditampilkan di log.
 */
function siapkan() {
  var props = PropertiesService.getScriptProperties();
  if (!props.getProperty('RAHASIA')) {
    props.setProperty('RAHASIA', Utilities.getUuid() + Utilities.getUuid().replace(/-/g, ''));
  }
  Logger.log('Siap. Kunci RAHASIA ada di Project Settings > Script properties.');
}

function doPost(e) {
  try {
    var rahasia = PropertiesService.getScriptProperties().getProperty('RAHASIA');
    if (!rahasia) {
      return balas({ ok: false, error: 'script belum dikonfigurasi, jalankan siapkan dulu' });
    }

    var p = JSON.parse(e.postData.contents);
    if (p.rahasia !== rahasia) {
      return balas({ ok: false, error: 'tidak diizinkan' });
    }
    if (p.aksi === 'cek') {
      return balas({ ok: true });
    }
    if (p.aksi === 'buat_sheet') {
      return buatSheet(p.judul, p.editor);
    }
    if (p.aksi === 'bagi') {
      return bagiSheet(p.sid, p.email, p.peran);
    }
    return balas({ ok: false, error: 'aksi tidak dikenal' });
  } catch (err) {
    return balas({ ok: false, error: String(err) });
  }
}

function buatSheet(judul, editor) {
  var nama = String(judul || '').replace(/[\\\/\r\n\t]/g, ' ').replace(/\s+/g, ' ').trim().substring(0, 100);
  if (nama.length < 3) {
    return balas({ ok: false, error: 'judul terlalu pendek' });
  }
  if (typeof editor !== 'string' || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(editor)) {
    return balas({ ok: false, error: 'email editor tidak valid' });
  }

  var file = SpreadsheetApp.create(nama);
  var id = file.getId();
  try {
    DriveApp.getFileById(id).addEditor(editor);
  } catch (err) {
    // Akses gagal diberikan: buang sheet yang terlanjur dibuat supaya tidak tertinggal.
    DriveApp.getFileById(id).setTrashed(true);
    return balas({ ok: false, error: 'gagal memberi akses ke service account: ' + String(err) });
  }
  return balas({ ok: true, id: id, url: file.getUrl() });
}

/**
 * Beri akses ke sheet yang dibuat jembatan ini. Sheet tetap milik akun ini, jadi kuota Drive-nya
 * tetap di akun ini. peran: 'edit' (default) atau 'lihat'.
 */
function bagiSheet(sid, email, peran) {
  if (typeof sid !== 'string' || !/^[A-Za-z0-9_-]{20,100}$/.test(sid)) {
    return balas({ ok: false, error: 'ID sheet tidak valid' });
  }
  if (typeof email !== 'string' || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return balas({ ok: false, error: 'email tidak valid' });
  }
  if (peran !== undefined && peran !== null && peran !== '' && peran !== 'edit' && peran !== 'lihat') {
    return balas({ ok: false, error: 'peran tidak dikenal' });
  }
  var file;
  try {
    file = DriveApp.getFileById(sid);
  } catch (err) {
    return balas({ ok: false, error: 'sheet tidak ditemukan di Drive akun jembatan' });
  }
  if (file.getMimeType() !== 'application/vnd.google-apps.spreadsheet') {
    return balas({ ok: false, error: 'file bukan Google Sheet' });
  }
  var lihat = peran === 'lihat';
  try {
    if (lihat) {
      file.addViewer(email);
    } else {
      file.addEditor(email);
    }
  } catch (err) {
    return balas({ ok: false, error: 'gagal membagikan sheet: ' + String(err) });
  }
  return balas({ ok: true, email: email, peran: lihat ? 'lihat' : 'edit' });
}

function balas(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
