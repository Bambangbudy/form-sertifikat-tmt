# -*- coding: utf-8 -*-
"""Baca/tulis ke Google Sheets. Satu Google Sheet AKTIF dipakai semua form,
dengan beberapa tab/worksheet di dalamnya - satu tab per "jenis form"
(Pendaftaran TMT, Kepuasan Pelanggan, dst).

Sheet aktif ditentukan tab "Daftar Sheet" di sheet utama (config.GOOGLE_SHEET_ID).
Kalau tab itu belum ada, sheet utama itu yang dipakai. Sheet baru dibuat lewat
jembatan Apps Script (apps-script-sheet.gs), karena service account tidak bisa
membuat file di Drive.

Butuh:
- File kredensial service account (lihat config.GOOGLE_CREDENTIALS_FILE)
- config.GOOGLE_SHEET_ID diisi ID Google Sheet utama
- Sheet-sheet itu sudah di-share (akses Editor) ke email service account
"""
import threading
import time
from datetime import datetime

import gspread
import requests
import google.auth.exceptions
from google.oauth2.service_account import Credentials

import config

_lock = threading.Lock()

# Kesalahan jaringan yang layak dicoba ulang (koneksi ke Google basi/putus
# sesaat - lumrah terjadi di proses server yang hidup lama). google-auth
# membungkus ulang error koneksi yang terjadi saat ambil/refresh token
# jadi TransportError, jadi itu juga perlu ditangkap - bukan cuma
# requests.exceptions langsung.
_ERROR_JARINGAN = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    google.auth.exceptions.TransportError,
)


def _dengan_retry(fn, percobaan=4, jeda=1.5):
    for i in range(percobaan):
        try:
            return fn()
        except _ERROR_JARINGAN:
            if i == percobaan - 1:
                raise
            time.sleep(jeda)


SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# --- Tab "Pendaftaran" (form sertifikat/TMT) ---
WORKSHEET_NAME = "Pendaftaran"
KOLOM = [
    "No", "Nama", "NIK", "Tempat Lahir", "Tanggal Lahir", "Pendidikan Terakhir",
    "Jurusan", "Angkatan", "Pekerjaan", "No. HP", "Email",
    "Pelatihan BLK yang Pernah Diikuti", "TMT / Skema yang Diikuti",
    "Waktu Daftar", "Keterangan",
]
_KEY_KE_LABEL = {
    "nama": "Nama", "nik": "NIK", "tempat_lahir": "Tempat Lahir",
    "tanggal_lahir": "Tanggal Lahir", "pendidikan": "Pendidikan Terakhir",
    "jurusan": "Jurusan", "angkatan": "Angkatan", "pekerjaan": "Pekerjaan",
    "no_hp": "No. HP", "email": "Email",
    "pelatihan_blk": "Pelatihan BLK yang Pernah Diikuti",
    "tmt": "TMT / Skema yang Diikuti", "keterangan": "Keterangan",
}

# --- Tab "Kepuasan Pelanggan" (survey CSAT) ---
WORKSHEET_KEPUASAN = "Kepuasan Pelanggan"
KOLOM_KEPUASAN = [
    "No", "Nama", "No. HP", "Pelatihan yang Diikuti",
    "Kepuasan Keseluruhan", "Kualitas Materi", "Kualitas Instruktur", "Fasilitas",
    "Akan Merekomendasikan", "Saran & Masukan", "Waktu Submit",
]
_KEY_KE_LABEL_KEPUASAN = {
    "nama": "Nama", "no_hp": "No. HP", "pelatihan": "Pelatihan yang Diikuti",
    "kepuasan_keseluruhan": "Kepuasan Keseluruhan", "kualitas_materi": "Kualitas Materi",
    "kualitas_instruktur": "Kualitas Instruktur", "fasilitas": "Fasilitas",
    "rekomendasi": "Akan Merekomendasikan", "saran": "Saran & Masukan",
}


# --- Tab "WI Basic" (pendaftaran khusus TMT WI Basic, dengan lampiran dokumen) ---
# Kolom lampiran berisi LINK berkas di Google Drive pemilik (lihat drive_io.py).
WORKSHEET_WI_BASIC = "WI Basic"
KOLOM_WI_BASIC = [
    "No", "Nama", "NIK", "Tempat Lahir", "Tanggal Lahir", "Pendidikan Terakhir",
    "Jurusan", "Angkatan", "Pekerjaan", "No. HP", "Email",
    "Pelatihan BLK yang Pernah Diikuti",
    "Ijazah Terakhir", "CV", "Sertifikat BLKI", "KTP", "Pas Foto",
    "Waktu Daftar", "Keterangan",
]
_KEY_KE_LABEL_WI_BASIC = {
    "nama": "Nama", "nik": "NIK", "tempat_lahir": "Tempat Lahir",
    "tanggal_lahir": "Tanggal Lahir", "pendidikan": "Pendidikan Terakhir",
    "jurusan": "Jurusan", "angkatan": "Angkatan", "pekerjaan": "Pekerjaan",
    "no_hp": "No. HP", "email": "Email",
    "pelatihan_blk": "Pelatihan BLK yang Pernah Diikuti",
    "ijazah": "Ijazah Terakhir", "cv": "CV", "sertifikat_blki": "Sertifikat BLKI",
    "ktp": "KTP", "pas_foto": "Pas Foto", "keterangan": "Keterangan",
}

# --- Tab "Data Anggota" (data anggota + lampiran dokumen; tanpa pilihan skema TMT) ---
# Isiannya sama dengan WI Basic; bedanya Angkatan ditaruh tepat setelah Nama.
WORKSHEET_ANGGOTA = "Data Anggota"
KOLOM_ANGGOTA = [
    "No", "Nama", "Angkatan", "NIK", "Tempat Lahir", "Tanggal Lahir", "Pendidikan Terakhir",
    "Jurusan", "Pekerjaan", "No. HP", "Email",
    "Pelatihan BLK yang Pernah Diikuti",
    "Ijazah Terakhir", "CV", "Sertifikat BLKI", "KTP", "Pas Foto",
    "Waktu Daftar", "Keterangan",
]
_KEY_KE_LABEL_ANGGOTA = _KEY_KE_LABEL_WI_BASIC

# --- Tab "Resertifikasi BNSP" (perpanjangan sertifikat welder BNSP, notulen rapat 27-11-2026) ---
WORKSHEET_RESERTIFIKASI = "Resertifikasi BNSP"
KOLOM_RESERTIFIKASI = [
    "No", "Nama", "Status Peserta", "Angkatan", "NIK", "Tempat Lahir", "Tanggal Lahir",
    "Pendidikan Terakhir", "Jurusan", "Pekerjaan", "No. HP", "Email",
    "Pelatihan BLK yang Pernah Diikuti",
    "Skema / Kualifikasi Welder", "No. Sertifikat BNSP Lama", "Masa Berlaku Sertifikat",
    "KTP", "Sertifikat BNSP Lama", "Ijazah Terakhir", "Pas Foto", "Surat Keterangan",
    "Waktu Daftar", "Keterangan",
]
_KEY_KE_LABEL_RESERTIFIKASI = {
    "nama": "Nama", "status_peserta": "Status Peserta", "angkatan": "Angkatan",
    "nik": "NIK", "tempat_lahir": "Tempat Lahir", "tanggal_lahir": "Tanggal Lahir",
    "pendidikan": "Pendidikan Terakhir", "jurusan": "Jurusan", "pekerjaan": "Pekerjaan",
    "no_hp": "No. HP", "email": "Email",
    "pelatihan_blk": "Pelatihan BLK yang Pernah Diikuti",
    "skema_welder": "Skema / Kualifikasi Welder", "no_sertifikat": "No. Sertifikat BNSP Lama",
    "masa_berlaku": "Masa Berlaku Sertifikat",
    "ktp": "KTP", "sertifikat_bnsp": "Sertifikat BNSP Lama", "ijazah": "Ijazah Terakhir",
    "pas_foto": "Pas Foto", "surat_keterangan": "Surat Keterangan", "keterangan": "Keterangan",
}


# Urutan tab untuk sheet baru: (nama tab, kolom). Tab pertama menggantikan Sheet1 bawaan.
TAB_FORM = [
    (WORKSHEET_NAME, KOLOM),
    (WORKSHEET_KEPUASAN, KOLOM_KEPUASAN),
    (WORKSHEET_WI_BASIC, KOLOM_WI_BASIC),
    (WORKSHEET_ANGGOTA, KOLOM_ANGGOTA),
    (WORKSHEET_RESERTIFIKASI, KOLOM_RESERTIFIKASI),
]

# Tab pencatat sheet, ada di sheet utama (config.GOOGLE_SHEET_ID).
NAMA_TAB_DAFTAR = "Daftar Sheet"
KOLOM_DAFTAR = ["No", "Nama Sheet", "ID", "Link", "Dibuat", "Status"]
KOLOM_DAFTAR_ID = KOLOM_DAFTAR.index("ID")
KOLOM_DAFTAR_STATUS = KOLOM_DAFTAR.index("Status")

# Form membaca ID sheet aktif dari cache singkat ini. Pindah sheet lewat admin langsung
# menimpa cache, jadi efeknya segera terasa di proses yang sama (Procfile: 1 worker, 4 thread).
TTL_AKTIF = 30
_kunci_aktif = threading.Lock()
_cache_aktif = {"id": None, "waktu": 0.0}


class KonfigurasiBelumLengkap(Exception):
    pass


class GagalSheet(Exception):
    """Pembuatan atau pemindahan sheet gagal (jembatan menolak, sheet tidak bisa diakses, dll)."""
    pass


def _client_gspread():
    # Sengaja TIDAK di-cache/disimpan sebagai variabel global. Server ini
    # jalan lama (proses tunggal, banyak request), dan koneksi HTTP yang
    # disimpan lama-lama bisa basi lalu gagal dengan error
    # "RemoteDisconnected" saat dipakai lagi. Bikin client baru tiap
    # panggilan itu murah (belum ada request jaringan sampai dipakai),
    # jadi lebih aman daripada menghemat sedikit waktu tapi rawan error.
    try:
        creds = Credentials.from_service_account_file(
            config.GOOGLE_CREDENTIALS_FILE, scopes=SCOPES
        )
    except FileNotFoundError:
        raise KonfigurasiBelumLengkap(
            f"File kredensial '{config.GOOGLE_CREDENTIALS_FILE}' belum ada. "
            "Ikuti langkah setup Google Sheets dulu."
        )
    return gspread.authorize(creds)


def _buka(sid):
    """Buka spreadsheet lewat ID dengan service account. Gagal = sheet belum di-share ke service account."""
    if not sid:
        raise KonfigurasiBelumLengkap("ID Google Sheet belum diisi (config.GOOGLE_SHEET_ID).")
    gc = _client_gspread()
    try:
        return gc.open_by_key(sid)
    except gspread.exceptions.APIError as e:
        raise KonfigurasiBelumLengkap(
            "Gagal membuka Google Sheet - pastikan sheet-nya sudah di-share "
            f"(akses Editor) ke email service account. Detail: {e}"
        )


def _baca_daftar():
    """Semua baris tab 'Daftar Sheet' di sheet utama. [] kalau tab itu belum ada."""
    sh = _buka(config.GOOGLE_SHEET_ID)
    try:
        ws = sh.worksheet(NAMA_TAB_DAFTAR)
    except gspread.exceptions.WorksheetNotFound:
        return []
    return ws.get_all_records(numericise_ignore=["all"])


def _set_cache(sid):
    with _kunci_aktif:
        _cache_aktif.update(id=sid, waktu=time.time())


def id_aktif():
    """ID Google Sheet yang dipakai form dan halaman admin sekarang."""
    with _kunci_aktif:
        if _cache_aktif["id"] and time.time() - _cache_aktif["waktu"] < TTL_AKTIF:
            return _cache_aktif["id"]
    baris = _dengan_retry(_baca_daftar)
    aktif = [str(b.get("ID", "")).strip() for b in baris
             if str(b.get("Status", "")).strip().lower() == "aktif" and str(b.get("ID", "")).strip()]
    sid = aktif[-1] if aktif else config.GOOGLE_SHEET_ID
    _set_cache(sid)
    return sid


def _worksheet(nama_tab, kolom):
    sh = _buka(id_aktif())
    try:
        return sh.worksheet(nama_tab)
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title=nama_tab, rows=2000, cols=len(kolom))
        ws.append_row(kolom, value_input_option="RAW")
        return ws


def sheet_url():
    return f"https://docs.google.com/spreadsheets/d/{id_aktif()}/edit"


def daftar_sheet():
    """Isi tab Daftar Sheet untuk halaman admin, urut seperti di tab."""
    return _dengan_retry(_baca_daftar)


# --- Pembuatan Google Sheet baru lewat jembatan Apps Script (apps-script-sheet.gs) ---

def _email_service_account():
    try:
        creds = Credentials.from_service_account_file(config.GOOGLE_CREDENTIALS_FILE, scopes=SCOPES)
    except FileNotFoundError:
        raise KonfigurasiBelumLengkap(
            f"File kredensial '{config.GOOGLE_CREDENTIALS_FILE}' belum ada. "
            "Ikuti langkah setup Google Sheets dulu."
        )
    return creds.service_account_email


def _panggil_jembatan(data):
    """Kirim satu aksi ke jembatan Apps Script. Return dict jawaban dengan ok=True."""
    if not (config.SHEET_SCRIPT_URL and config.SHEET_RAHASIA):
        raise KonfigurasiBelumLengkap("SHEET_SCRIPT_URL / SHEET_RAHASIA belum diisi di Render.")
    try:
        resp = requests.post(config.SHEET_SCRIPT_URL, json=dict(data, rahasia=config.SHEET_RAHASIA), timeout=90)
    except requests.RequestException as e:
        raise GagalSheet(f"Tidak bisa menghubungi jembatan Sheet ({type(e).__name__}).")
    try:
        hasil = resp.json()
    except ValueError:
        raise GagalSheet(f"Jawaban jembatan Sheet bukan JSON (HTTP {resp.status_code}).")
    if not isinstance(hasil, dict) or resp.status_code >= 300 or not hasil.get("ok"):
        galat = hasil.get("error") if isinstance(hasil, dict) else hasil
        raise GagalSheet(f"Jembatan Sheet menolak: {str(galat)[:200]}")
    return hasil


def periksa_jembatan():
    """Tes ringan: jembatan hidup dan kuncinya cocok. Tidak membuat apa pun."""
    _panggil_jembatan({"aksi": "cek"})


def periksa_email(email):
    """Pastikan alamat email punya bentuk dasar yang benar, misalnya nama@gmail.com. Return huruf kecil."""
    email = str(email or "").strip()
    nama, _, domain = email.partition("@")
    if not nama or not domain or "@" in domain or any(c.isspace() for c in email):
        raise GagalSheet("Email Gmail tidak valid.")
    if "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise GagalSheet("Email Gmail tidak valid.")
    return email.lower()


def bagikan_sheet(sid, email, peran="edit"):
    """Minta jembatan memberi akses ke sheet ini: "edit" atau "lihat". Sheet tetap milik akun jembatan."""
    email = periksa_email(email)
    if peran not in ("edit", "lihat"):
        raise GagalSheet("Pilihan akses tidak dikenal.")
    try:
        _panggil_jembatan({"aksi": "bagi", "sid": str(sid or ""), "email": email, "peran": peran})
    except GagalSheet as e:
        if "aksi tidak dikenal" in str(e):
            raise GagalSheet("Jembatan Sheet belum diperbarui untuk fitur berbagi akses. "
                             "Perbarui skrip jembatan dulu (lihat petunjuk di halaman ini).") from e
        raise


def _siapkan_tab(sh):
    """Sheet baru: Sheet1 bawaan jadi tab form pertama, sisanya ditambah. Setiap tab diberi baris judul."""
    nama_pertama, kolom_pertama = TAB_FORM[0]
    ws = sh.sheet1
    ws.update_title(nama_pertama)
    ws.append_row(kolom_pertama, value_input_option="RAW")
    for nama_tab, kolom in TAB_FORM[1:]:
        ws = sh.add_worksheet(title=nama_tab, rows=2000, cols=len(kolom))
        ws.append_row(kolom, value_input_option="RAW")


def _baris_daftar(no, nama, sid, status):
    return [str(no), nama, sid, f"https://docs.google.com/spreadsheets/d/{sid}/edit",
            datetime.now().strftime("%Y-%m-%d %H:%M"), status]


def _sel(baris, i):
    return (baris[i] if len(baris) > i else "").strip()


def _catat_daftar(judul, sid):
    """Catat sheet baru di tab Daftar Sheet: yang 'aktif' jadi 'arsip', sheet baru jadi 'aktif'.
    Pemanggil wajib memegang _lock."""
    sh = _buka(config.GOOGLE_SHEET_ID)
    try:
        ws = sh.worksheet(NAMA_TAB_DAFTAR)
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title=NAMA_TAB_DAFTAR, rows=200, cols=len(KOLOM_DAFTAR))
        ws.append_row(KOLOM_DAFTAR, value_input_option="RAW")
    semua = ws.get_all_values()
    if not any(_sel(b, KOLOM_DAFTAR_STATUS).lower() == "aktif" for b in semua[1:]):
        # Belum ada yang tercatat aktif: sheet utama itulah yang dipakai sampai sekarang.
        ws.append_row(_baris_daftar(len(semua), "Sheet utama (awal)", config.GOOGLE_SHEET_ID, "aktif"),
                      value_input_option="RAW")
        semua = ws.get_all_values()
    for nomor, baris in enumerate(semua[1:], start=2):
        if _sel(baris, KOLOM_DAFTAR_STATUS).lower() == "aktif":
            ws.update_cell(nomor, KOLOM_DAFTAR_STATUS + 1, "arsip")
    ws.append_row(_baris_daftar(len(semua), judul, sid, "aktif"), value_input_option="RAW")


def buat_sheet_baru(judul):
    """Minta jembatan Apps Script membuat Google Sheet baru di Drive pemilik, siapkan tab form-nya,
    lalu jadikan sheet itu aktif. Return dict {id, url}."""
    judul = " ".join(str(judul or "").split())[:100]
    if len(judul) < 3:
        raise GagalSheet("Nama Google Sheet minimal 3 karakter.")
    hasil = _panggil_jembatan({"aksi": "buat_sheet", "judul": judul, "editor": _email_service_account()})
    sid = str(hasil.get("id") or "").strip()
    if not sid:
        raise GagalSheet("Jembatan tidak mengembalikan ID Google Sheet baru.")
    url = f"https://docs.google.com/spreadsheets/d/{sid}/edit"
    sh, galat = None, None
    for percobaan in range(4):
        # Izin Drive kadang baru terbaca beberapa detik setelah dibagikan, jadi coba beberapa kali.
        try:
            sh = _buka(sid)
            break
        except KonfigurasiBelumLengkap as e:
            galat = e
            if percobaan < 3:
                time.sleep(2)
    if sh is None:
        raise GagalSheet(f"Sheet sudah dibuat ({url}) tapi belum bisa diakses service account. {galat}")
    try:
        _siapkan_tab(sh)
        with _lock:
            _catat_daftar(judul, sid)
    except Exception as e:
        raise GagalSheet(f"Sheet sudah dibuat ({url}) tapi belum selesai disiapkan: {str(e)[:200]}. "
                         "Hapus sheet itu di Drive kalau tidak dipakai.")
    _set_cache(sid)
    return {"id": sid, "url": url}


def _tab_daftar(sh):
    try:
        return sh.worksheet(NAMA_TAB_DAFTAR)
    except gspread.exceptions.WorksheetNotFound:
        raise GagalSheet("Daftar Google Sheet belum ada. Buat Google Sheet baru dulu.")


def pindah_aktif(sid):
    """Jadikan sheet yang sudah tercatat di daftar sebagai sheet aktif."""
    sid = str(sid or "").strip()
    if not sid:
        raise GagalSheet("ID Google Sheet kosong.")
    with _lock:
        ws = _tab_daftar(_buka(config.GOOGLE_SHEET_ID))
        semua = ws.get_all_values()
        if not any(_sel(b, KOLOM_DAFTAR_ID) == sid for b in semua[1:]):
            raise GagalSheet("Sheet itu tidak ada di daftar.")
        _buka(sid)  # service account harus masih punya akses sebelum sheet ini dijadikan aktif
        for nomor, baris in enumerate(semua[1:], start=2):
            baru = "aktif" if _sel(baris, KOLOM_DAFTAR_ID) == sid else "arsip"
            if _sel(baris, KOLOM_DAFTAR_STATUS).lower() != baru:
                ws.update_cell(nomor, KOLOM_DAFTAR_STATUS + 1, baru)
    _set_cache(sid)


# --- Form buatan admin (dinamis). Definisi form ada di tab "Daftar Form" pada sheet utama.
# Tanggapan tiap form masuk ke tab "F-<kode>" pada sheet yang sedang aktif. ---
NAMA_TAB_FORM = "Daftar Form"
KOLOM_FORM = ["Kode", "Nama", "Aktif", "Dibuat", "Definisi", "ID Sheet"]
_FORM_KODE = KOLOM_FORM.index("Kode")
_FORM_NAMA = KOLOM_FORM.index("Nama")
_FORM_AKTIF = KOLOM_FORM.index("Aktif")
_FORM_DEFINISI = KOLOM_FORM.index("Definisi")


def nama_tab_tanggapan(kode):
    return f"F-{kode}"


def _tab_form(sh, buat=False):
    try:
        return sh.worksheet(NAMA_TAB_FORM)
    except gspread.exceptions.WorksheetNotFound:
        if not buat:
            return None
        ws = sh.add_worksheet(title=NAMA_TAB_FORM, rows=200, cols=len(KOLOM_FORM))
        ws.append_row(KOLOM_FORM, value_input_option="RAW")
        return ws


def _baca_form_mentah():
    ws = _tab_form(_buka(config.GOOGLE_SHEET_ID))
    if ws is None:
        return []
    return ws.get_all_records(numericise_ignore=["all"])


def daftar_form():
    """Semua form buatan admin, urut seperti di tab Daftar Form."""
    return _dengan_retry(_baca_form_mentah)


def ambil_form(kode):
    for baris in daftar_form():
        if str(baris.get("Kode", "")).strip() == kode:
            return baris
    return None


def _cari_baris_form(ws, kode):
    for nomor, baris in enumerate(ws.get_all_values()[1:], start=2):
        if _sel(baris, _FORM_KODE) == kode:
            return nomor
    return None


NAMA_TAB_TANGGAPAN = "Tanggapan"


def url_sheet(sid):
    """Alamat Google Sheet dari ID-nya."""
    return f"https://docs.google.com/spreadsheets/d/{sid}/edit"


def _pastikan_kolom_sheet_form(ws):
    """Tab Daftar Form yang dibuat sebelum kolom ID Sheet ada: tambahkan kolom dan judulnya sekali.
    Tab lama dibuat dengan jumlah kolom lama, sedangkan Google Sheets menolak penulisan di luar grid
    (exceeds grid limits). Karena itu grid diperluas dulu sampai cukup untuk semua kolom form."""
    if ws.col_count < len(KOLOM_FORM):
        ws.add_cols(len(KOLOM_FORM) - ws.col_count)
    header = ws.row_values(1)
    if "ID Sheet" not in header:
        ws.update_cell(1, len(header) + 1, "ID Sheet")


def buat_sheet_form(judul, kolom):
    """Buat Google Sheet khusus satu form lewat jembatan (sheet dimiliki akun jembatan), lalu tulis judul kolom
    di tab pertama. Return ID sheet. Dipanggil sebelum form disimpan, jadi kalau gagal tidak ada form tersimpan."""
    judul = " ".join(str(judul or "").split())[:100]
    if len(judul) < 3:
        raise GagalSheet("Nama form minimal 3 karakter.")
    hasil = _panggil_jembatan({"aksi": "buat_sheet", "judul": f"Form - {judul}"[:100],
                               "editor": _email_service_account()})
    sid = str(hasil.get("id") or "").strip()
    if not sid:
        raise GagalSheet("Jembatan tidak mengembalikan ID Google Sheet baru.")
    url = url_sheet(sid)
    sh, galat = None, None
    for percobaan in range(4):
        # Izin Drive kadang baru terbaca beberapa detik setelah dibagikan, jadi coba beberapa kali.
        try:
            sh = _buka(sid)
            break
        except KonfigurasiBelumLengkap as e:
            galat = e
            if percobaan < 3:
                time.sleep(2)
    if sh is None:
        raise GagalSheet(f"Google Sheet form sudah dibuat ({url}) tapi belum bisa diakses service account. {galat}")
    try:
        ws = sh.sheet1
        ws.update_title(NAMA_TAB_TANGGAPAN)
        ws.append_row(kolom, value_input_option="RAW")
    except Exception as e:
        raise GagalSheet(f"Google Sheet form sudah dibuat ({url}) tapi belum selesai disiapkan: {str(e)[:200]}. "
                         "Hapus sheet itu di Drive kalau tidak dipakai.")
    return sid


def _tab_tanggapan(kode, kolom, sid):
    """Tab tempat tanggapan form disimpan: sheet sendiri (kalau ada sid), atau tab F-<kode> di sheet aktif."""
    if sid:
        return _buka(sid).sheet1
    return _worksheet(nama_tab_tanggapan(kode), kolom)


def simpan_form(kode, nama, aktif, definisi_json, baru, sheet_id=""):
    """Tambah form baru (baru=True) atau ubah form yang sudah ada. aktif: "ya" atau "tidak".
    sheet_id: Google Sheet khusus form itu. Kosong untuk form lama, yang memakai sheet aktif."""
    with _lock:
        ws = _tab_form(_buka(config.GOOGLE_SHEET_ID), buat=True)
        nomor = _cari_baris_form(ws, kode)
        if baru:
            if nomor is not None:
                raise GagalSheet("Kode form itu sudah dipakai. Ganti nama form.")
            _pastikan_kolom_sheet_form(ws)
            ws.append_row([kode, nama, aktif, datetime.now().strftime("%Y-%m-%d %H:%M"), definisi_json,
                           sheet_id or ""], value_input_option="RAW")
            return
        if nomor is None:
            raise GagalSheet("Form itu tidak ditemukan.")
        ws.update_cell(nomor, _FORM_NAMA + 1, nama)
        ws.update_cell(nomor, _FORM_AKTIF + 1, aktif)
        ws.update_cell(nomor, _FORM_DEFINISI + 1, definisi_json)


def hapus_form(kode):
    """Hapus form dari Daftar Form. Tanggapan dan Google Sheet-nya tidak ikut terhapus (tetap ada di Drive)."""
    with _lock:
        ws = _tab_form(_buka(config.GOOGLE_SHEET_ID))
        nomor = _cari_baris_form(ws, kode) if ws is not None else None
        if nomor is None:
            raise GagalSheet("Form itu tidak ditemukan.")
        ws.delete_rows(nomor)


def ubah_aktif_form(kode, aktif):
    with _lock:
        ws = _tab_form(_buka(config.GOOGLE_SHEET_ID), buat=True)
        nomor = _cari_baris_form(ws, kode)
        if nomor is None:
            raise GagalSheet("Form itu tidak ditemukan.")
        ws.update_cell(nomor, _FORM_AKTIF + 1, aktif)


def pastikan_tab_tanggapan(kode, kolom, sid=None):
    """Tab tanggapan form ada, dan header-nya memuat semua kolom form. Tanpa sid: tab di sheet aktif (form lama)."""
    with _lock:
        ws = _tab_tanggapan(kode, kolom, sid)
        header = ws.row_values(1)
        for k in kolom:
            if k not in header:
                header.append(k)
                ws.update_cell(1, len(header), k)


def _huruf_kolom(n):
    """Nomor kolom ke huruf: 1 -> A, 26 -> Z, 27 -> AA."""
    huruf = ""
    while n:
        n, sisa = divmod(n - 1, 26)
        huruf = chr(65 + sisa) + huruf
    return huruf


def _norm_nilai(nilai):
    return " ".join(str(nilai).split()).lower()


def _nomor_tanggapan_sama(semua, idx, nilai):
    """Nomor baris sheet (mulai 1) tanggapan TERBARU yang nilai kolom idx-nya sama. None kalau tidak ada."""
    cari = _norm_nilai(nilai)
    if not cari:
        return None
    for i in range(len(semua) - 1, 0, -1):
        baris = semua[i]
        if idx < len(baris) and _norm_nilai(baris[idx]) == cari:
            return i + 1
    return None


def tulis_tanggapan(kode, kolom, data, timpa_pada=None, sid=None):
    """Simpan satu tanggapan. data: dict label -> nilai (lampiran berisi link Drive).
    timpa_pada: label kolom pengenal. Kalau nilainya sama dengan tanggapan yang sudah ada,
    baris itu diperbarui: No tetap, isian yang kosong tetap memakai nilai lama.
    sid: Google Sheet khusus form (kosong untuk form lama, yang memakai sheet aktif).
    Return "baru" atau "diperbarui"."""
    def _tulis():
        with _lock:
            ws = _tab_tanggapan(kode, kolom, sid)
            header = ws.row_values(1)
            for k in kolom:
                if k not in header:
                    header.append(k)
                    ws.update_cell(1, len(header), k)
            waktu = datetime.now().strftime("%Y-%m-%d %H:%M")
            if timpa_pada and timpa_pada in header:
                semua = ws.get_all_values()
                nomor = _nomor_tanggapan_sama(semua, header.index(timpa_pada), data.get(timpa_pada, ""))
                if nomor is not None:
                    lama = semua[nomor - 1] + [""] * len(header)
                    baru = []
                    for j, k in enumerate(header):
                        if k == "Waktu Daftar":
                            baru.append(waktu)
                        elif k != "No" and str(data.get(k, "")).strip():
                            baru.append(str(data[k]))
                        else:
                            baru.append(lama[j])
                    ws.update(values=[baru], range_name=f"A{nomor}:{_huruf_kolom(len(header))}{nomor}")
                    return "diperbarui"
            jumlah = len(ws.get_all_values()) - 1
            nilai = {"No": jumlah + 1, "Waktu Daftar": waktu}
            nilai.update(data)
            ws.append_row([str(nilai.get(k, "")) for k in header], value_input_option="RAW")
            return "baru"
    return _dengan_retry(_tulis)


def baca_tanggapan(kode, kolom, sid=None):
    def _baca():
        with _lock:
            ws = _tab_tanggapan(kode, kolom, sid)
            return ws.get_all_records(numericise_ignore=["all"])
    return _dengan_retry(_baca)


def _baca_semua_generik(nama_tab, kolom):
    with _lock:
        ws = _worksheet(nama_tab, kolom)
        # numericise_ignore=['all']: biarkan semua sel sebagai teks. Kalau tidak, gspread
        # mengubah "081234567890" jadi angka 81234567890 (nol di depan hilang) di halaman admin.
        records = ws.get_all_records(numericise_ignore=["all"])
    return [r for r in records if str(r.get("Nama", "")).strip()]


def _tambah_baris_generik(nama_tab, kolom, key_ke_label, data, kolom_waktu):
    with _lock:
        ws = _worksheet(nama_tab, kolom)
        header = ws.row_values(1)
        jumlah_baris_data = len(ws.get_all_values()) - 1

        nilai = {"No": jumlah_baris_data + 1}
        if kolom_waktu:
            nilai[kolom_waktu] = datetime.now().strftime("%Y-%m-%d %H:%M")
        for key, label in key_ke_label.items():
            nilai[label] = data.get(key, "")

        baris = [str(nilai.get(label, "")) for label in header]
        ws.append_row(baris, value_input_option="RAW")


# --- API publik: Pendaftaran TMT (tidak berubah, dipakai app.py yang sudah ada) ---

def baca_semua():
    return _dengan_retry(lambda: _baca_semua_generik(WORKSHEET_NAME, KOLOM))


def tambah_pendaftar(data):
    """data: dict dengan key dari _KEY_KE_LABEL (satu nilai 'tmt' per panggilan)."""
    return _dengan_retry(lambda: _tambah_baris_generik(
        WORKSHEET_NAME, KOLOM, _KEY_KE_LABEL, data, "Waktu Daftar"))


# --- API publik: Kepuasan Pelanggan ---

def baca_semua_kepuasan():
    return _dengan_retry(lambda: _baca_semua_generik(WORKSHEET_KEPUASAN, KOLOM_KEPUASAN))


def tambah_kepuasan(data):
    """data: dict dengan key dari _KEY_KE_LABEL_KEPUASAN."""
    return _dengan_retry(lambda: _tambah_baris_generik(
        WORKSHEET_KEPUASAN, KOLOM_KEPUASAN, _KEY_KE_LABEL_KEPUASAN, data, "Waktu Submit"))


# --- API publik: Pendaftaran TMT WI Basic ---

def baca_semua_wi_basic():
    return _dengan_retry(lambda: _baca_semua_generik(WORKSHEET_WI_BASIC, KOLOM_WI_BASIC))


def tambah_wi_basic(data):
    """data: dict dengan key dari _KEY_KE_LABEL_WI_BASIC (berkas = link Drive)."""
    return _dengan_retry(lambda: _tambah_baris_generik(
        WORKSHEET_WI_BASIC, KOLOM_WI_BASIC, _KEY_KE_LABEL_WI_BASIC, data, "Waktu Daftar"))


# --- API publik: Data Anggota ---

def baca_semua_anggota():
    return _dengan_retry(lambda: _baca_semua_generik(WORKSHEET_ANGGOTA, KOLOM_ANGGOTA))


def tambah_anggota(data):
    """data: dict dengan key dari _KEY_KE_LABEL_ANGGOTA (berkas = link Drive)."""
    return _dengan_retry(lambda: _tambah_baris_generik(
        WORKSHEET_ANGGOTA, KOLOM_ANGGOTA, _KEY_KE_LABEL_ANGGOTA, data, "Waktu Daftar"))


# --- API publik: Resertifikasi welder BNSP ---

def baca_semua_resertifikasi():
    return _dengan_retry(lambda: _baca_semua_generik(WORKSHEET_RESERTIFIKASI, KOLOM_RESERTIFIKASI))


def tambah_resertifikasi(data):
    """data: dict dengan key dari _KEY_KE_LABEL_RESERTIFIKASI (berkas = link Drive)."""
    return _dengan_retry(lambda: _tambah_baris_generik(
        WORKSHEET_RESERTIFIKASI, KOLOM_RESERTIFIKASI, _KEY_KE_LABEL_RESERTIFIKASI, data, "Waktu Daftar"))
