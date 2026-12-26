# -*- coding: utf-8 -*-
"""
Server web pendaftaran sertifikat / TMT.

Cara jalankan:
    python app.py

Buka http://localhost:5000 di komputer ini, atau dari HP/komputer lain
yang SATU JARINGAN WIFI lewat alamat IP yang dicetak saat server jalan.
ini BUKAN hosting online.

Halaman:
    "/"           -> publik, form pendaftaran (Nominatif Calon Peserta Pelatihan)
    "/login"      -> masuk sebagai admin (password di config.py)
    "/admin"      -> khusus admin, lihat semua data (termasuk NIK & kontak) + link ke Google Sheet

Datanya disimpan di Google Sheets. Setup awal (sekali saja, sudah dilakukan):
service account dibuat di GCP project "berbagidocument", kredensialnya di
service_account.json, sheet ID + path kredensial dikonfigurasi di config.py,
dan sheet-nya sudah di-share (akses Editor) ke email service account itu.
"""
import json
import os
import re
import socket
import threading
import time
from functools import wraps

from flask import Flask, abort, request, redirect, url_for, session, render_template

import berkas_umum
import config
import drive_io
from sheets_io import (
    baca_semua, tambah_pendaftar, sheet_url, KonfigurasiBelumLengkap, KOLOM,
    baca_semua_kepuasan, tambah_kepuasan, KOLOM_KEPUASAN,
    baca_semua_wi_basic, tambah_wi_basic, KOLOM_WI_BASIC,
    baca_semua_anggota, tambah_anggota, KOLOM_ANGGOTA,
    baca_semua_resertifikasi, tambah_resertifikasi, KOLOM_RESERTIFIKASI,
)
from sheets_io import (
    buat_sheet_baru, daftar_sheet, GagalSheet, id_aktif, pindah_aktif, periksa_jembatan,
    bagikan_sheet, periksa_email,
)
from sheets_io import (
    ambil_form, baca_tanggapan, daftar_form, pastikan_tab_tanggapan, simpan_form,
    tulis_tanggapan, ubah_aktif_form, buat_sheet_form, url_sheet, hapus_form,
)

PERSYARATAN_TMT = {
    "WI Standard 180 JP": "Minimal D3, pengalaman sebagai welder minimal 2 tahun",
    "K3 Umum": "Minimal D3",
    "K3 Listrik": "Minimal S1, pengalaman di bidang kelistrikan minimal 2 tahun",
    "TKBKT": "Minimal SLTA, minimal 1 tahun bekerja di bidang TKBKT",
    "Scaffolder": "Minimal SLTA, minimal 2 tahun di bidang scaffolder",
    "SIO Crane": "Minimal SLTA, minimal 1 tahun di bidang crane",
    "SIO Forklift": "Minimal SLTA, minimal 1 tahun di bidang forklift",
    "Expert": "Minimal S1, pengalaman minimal 5 tahun di bidang terkait",
}
OPSI_TMT = list(PERSYARATAN_TMT.keys())

# Isi SYARAT_WI_BASIC (teks) kalau persyaratan WI Basic sudah ada;
# kosong = kotak persyaratan tidak ditampilkan di form /wi-basic.
SYARAT_WI_BASIC = ""
# (nama field, label di form & di nama file, ekstensi yang diizinkan, wajib?)
_DOK = {"pdf", "jpg", "jpeg", "png"}
_FOTO = {"jpg", "jpeg", "png"}
BERKAS_FORM = [
    ("ijazah", "Ijazah Terakhir", _DOK, True),
    ("cv", "CV", {"pdf"}, True),
    ("sertifikat_blki", "Sertifikat BLKI", _DOK, True),
    ("ktp", "KTP", _DOK, True),
    ("pas_foto", "Pas Foto", _FOTO, True),
]
# Persyaratan resertifikasi welder BNSP sesuai notulen rapat 27-11-2026.
# Jenis surat keterangan belum dipastikan rapat -> lampiran ini opsional (boleh menyusul).
BERKAS_RESERTIFIKASI = [
    ("ktp", "KTP", _DOK, True),
    ("sertifikat_bnsp", "Sertifikat BNSP Lama", _DOK, True),
    ("ijazah", "Ijazah Terakhir", _DOK, True),
    ("pas_foto", "Pas Foto", _FOTO, True),
    ("surat_keterangan", "Surat Keterangan", _DOK, False),
]
FIELD_TEKS_BERKAS = ("nama", "nik", "tempat_lahir", "tanggal_lahir", "pendidikan", "jurusan",
                     "angkatan", "pekerjaan", "no_hp", "email", "pelatihan_blk")
LABEL_FIELD = {"nik": "NIK", "no_hp": "Nomor HP", "tanggal_lahir": "Tanggal lahir",
               "tempat_lahir": "Tempat lahir", "angkatan": "Angkatan"}

# Form data diri + lampiran dokumen. Satu entri per form; form baru = tambah entri di sini,
# tab Google Sheet-nya di sheets_io.py, dan satu rute di bawah.
FORM_BERKAS = {
    "wi_basic": {
        "judul_halaman": "Pendaftaran TMT WI Basic",
        "judul_kartu": "Nominatif Calon Peserta Pelatihan - TMT WI Basic",
        "pengantar": "Isi data diri dan lampirkan dokumen yang diminta. Semua lampiran wajib.",
        "tombol": "Kirim Pendaftaran",
        "awalan_berkas": "WI Basic",
        "pesan_sukses": 'Terima kasih, "{nama}" berhasil didaftarkan untuk TMT WI Basic. Berkas Anda sudah kami terima.',
        "syarat": SYARAT_WI_BASIC,
        "angkatan_wajib": False,
        "simpan": tambah_wi_basic,
    },
    "anggota": {
        "judul_halaman": "Data Anggota",
        "judul_kartu": "Pendataan Anggota",
        "pengantar": "Isi data diri dan lampirkan dokumen yang diminta. Nama dan angkatan wajib diisi, semua lampiran wajib.",
        "tombol": "Kirim Data Anggota",
        "awalan_berkas": "Anggota",
        "pesan_sukses": 'Terima kasih, "{nama}" sudah tercatat sebagai anggota. Berkas Anda sudah kami terima.',
        "syarat": "",
        "angkatan_wajib": True,
        "simpan": tambah_anggota,
    },
    "resertifikasi": {
        "judul_halaman": "Resertifikasi Welder BNSP",
        "judul_kartu": "Pendaftaran Resertifikasi (Perpanjangan) Sertifikat Welder BNSP",
        "pengantar": "Khusus welder yang sudah memegang sertifikat BNSP. Isi data diri dan lampirkan "
                     "dokumen yang diminta. Panitia akan menghubungi lewat WhatsApp.",
        "info": [
            "Jadwal: 7-9 Desember 2026 (3 hari).",
            "Tanpa biaya sertifikasi.",
            "Alumni BLKI diprioritaskan; peserta umum boleh mendaftar.",
            "Kuota terbatas - pendaftaran ditutup bila kuota terpenuhi.",
        ],
        "tombol": "Kirim Pendaftaran Resertifikasi",
        "awalan_berkas": "Resertifikasi BNSP",
        "pesan_sukses": 'Terima kasih, "{nama}" berhasil didaftarkan untuk resertifikasi welder BNSP. '
                        'Berkas Anda sudah kami terima.',
        "syarat": "KTP, sertifikat BNSP lama, ijazah terakhir, pas foto, dan surat keterangan "
                  "(jenis surat akan dikonfirmasi panitia - boleh menyusul).",
        "angkatan_wajib": False,
        "wajib": ["nik", "no_hp", "tempat_lahir", "tanggal_lahir"],
        "berkas": BERKAS_RESERTIFIKASI,
        "ekstra": [
            {"field": "status_peserta", "label": "Status Peserta", "jenis": "pilihan", "wajib": True,
             "opsi": ["Alumni BLKI", "Umum"]},
            {"field": "skema_welder", "label": "Skema / Kualifikasi Welder di Sertifikat Lama",
             "jenis": "teks", "wajib": True, "placeholder": "contoh: Welder SMAW 3G"},
            {"field": "no_sertifikat", "label": "Nomor Sertifikat BNSP Lama", "jenis": "teks", "wajib": True},
            {"field": "masa_berlaku", "label": "Masa Berlaku Sertifikat Lama (tanggal habis)",
             "jenis": "tanggal", "wajib": False},
        ],
        "simpan": tambah_resertifikasi,
    },
}

app = Flask(__name__)
app.secret_key = os.environ.get("TMT_SECRET_KEY", "ganti-kalau-mau-di-hosting-" + os.urandom(8).hex())
app.config["MAX_CONTENT_LENGTH"] = 18 * 1024 * 1024  # total satu permintaan, termasuk 5 berkas @ maks 3 MB
# Form admin (buat/aktifkan sheet) memakai POST tanpa token CSRF. Lax menahan cookie sesi
# dari pengiriman form lintas situs, dan navigasi biasa dalam situs ini tetap berjalan.
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"


@app.errorhandler(413)
def terlalu_besar(_e):
    return ("Ukuran total berkas terlalu besar (maksimal 18 MB per pendaftaran). "
            "Kecilkan berkasnya lalu kirim ulang."), 413


def perlu_login(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("admin_ok"):
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


@app.route("/", methods=["GET", "POST"])
def form():
    pesan = ""
    berhasil = False
    nilai = {}

    if request.method == "POST":
        nilai = {
            "nama": request.form.get("nama", "").strip(),
            "nik": request.form.get("nik", "").strip(),
            "tempat_lahir": request.form.get("tempat_lahir", "").strip(),
            "tanggal_lahir": request.form.get("tanggal_lahir", "").strip(),
            "pendidikan": request.form.get("pendidikan", "").strip(),
            "jurusan": request.form.get("jurusan", "").strip(),
            "angkatan": request.form.get("angkatan", "").strip(),
            "pekerjaan": request.form.get("pekerjaan", "").strip(),
            "no_hp": request.form.get("no_hp", "").strip(),
            "email": request.form.get("email", "").strip(),
            "pelatihan_blk": request.form.get("pelatihan_blk", "").strip(),
        }
        tmt_dipilih = [t for t in request.form.getlist("tmt") if t in OPSI_TMT]
        nilai["tmt"] = tmt_dipilih

        if not nilai["nama"]:
            pesan = "Nama wajib diisi."
        elif not tmt_dipilih:
            pesan = "Pilih minimal satu TMT / skema pelatihan."
        elif nilai["nik"] and (not nilai["nik"].isdigit() or len(nilai["nik"]) != 16):
            pesan = "NIK harus 16 digit angka (atau dikosongkan kalau belum ada)."
        else:
            try:
                for tmt in tmt_dipilih:
                    baris = dict(nilai)
                    baris["tmt"] = tmt
                    tambah_pendaftar(baris)
                pesan = f'Terima kasih, "{nilai["nama"]}" berhasil didaftarkan untuk: {", ".join(tmt_dipilih)}.'
                berhasil = True
                nilai = {}
            except KonfigurasiBelumLengkap as e:
                pesan = f"Belum bisa menyimpan data - setup Google Sheets belum selesai: {e}"
            except Exception:
                app.logger.exception("Gagal menyimpan pendaftaran")
                pesan = "Gagal menyimpan data karena gangguan sementara - silakan coba lagi."

    return render_template("form.html", pesan=pesan, berhasil=berhasil, nilai=nilai,
                           opsi_tmt=OPSI_TMT, syarat_tmt=PERSYARATAN_TMT)


@app.route("/kepuasan", methods=["GET", "POST"])
def kepuasan():
    pesan = ""
    berhasil = False
    nilai = {}

    if request.method == "POST":
        nilai = {
            "nama": request.form.get("nama", "").strip(),
            "no_hp": request.form.get("no_hp", "").strip(),
            "pelatihan": request.form.get("pelatihan", "").strip(),
            "kepuasan_keseluruhan": request.form.get("kepuasan_keseluruhan", "").strip(),
            "kualitas_materi": request.form.get("kualitas_materi", "").strip(),
            "kualitas_instruktur": request.form.get("kualitas_instruktur", "").strip(),
            "fasilitas": request.form.get("fasilitas", "").strip(),
            "rekomendasi": request.form.get("rekomendasi", "").strip(),
            "saran": request.form.get("saran", "").strip(),
        }
        wajib = ["kepuasan_keseluruhan", "kualitas_materi", "kualitas_instruktur", "fasilitas"]
        if any(not nilai[k] for k in wajib):
            pesan = "Semua penilaian (1-5) wajib diisi."
        else:
            try:
                tambah_kepuasan(nilai)
                pesan = "Terima kasih atas penilaian Anda!"
                berhasil = True
                nilai = {}
            except KonfigurasiBelumLengkap as e:
                pesan = f"Belum bisa menyimpan data - setup Google Sheets belum selesai: {e}"
            except Exception:
                app.logger.exception("Gagal menyimpan survey kepuasan")
                pesan = "Gagal menyimpan data karena gangguan sementara - silakan coba lagi."

    return render_template("kepuasan.html", pesan=pesan, berhasil=berhasil, nilai=nilai,
                           opsi_pelatihan=OPSI_TMT)


def _validasi_berkas(file_storage, label, diizinkan):
    """Return pesan error (str) atau None kalau berkas valid."""
    if not file_storage or not file_storage.filename:
        return f"{label} wajib dilampirkan."
    if berkas_umum.ekstensi(file_storage) not in diizinkan:
        return f"{label} harus berformat {', '.join(sorted(diizinkan)).upper()}."
    file_storage.seek(0, os.SEEK_END)
    ukuran = file_storage.tell()
    file_storage.seek(0)
    if ukuran == 0:
        return f"{label} kosong."
    if ukuran > config.MAX_UPLOAD_SIZE:
        return f"{label} maksimal {config.MAX_UPLOAD_SIZE // (1024 * 1024)} MB."
    return berkas_umum.periksa_isi(file_storage, label)


def _form_berkas(kunci):
    """Logika bersama form data diri + 5 lampiran (lihat FORM_BERKAS)."""
    k = FORM_BERKAS[kunci]
    daftar_berkas = k.get("berkas", BERKAS_FORM)
    ekstra = k.get("ekstra", [])
    wajib = list(k.get("wajib", []))
    if k["angkatan_wajib"]:
        wajib.append("angkatan")
    pesan = ""
    berhasil = False
    nilai = {}

    if request.method == "POST":
        nilai = {f: request.form.get(f, "").strip() for f in FIELD_TEKS_BERKAS}
        for e in ekstra:
            nilai[e["field"]] = request.form.get(e["field"], "").strip()

        kosong = [LABEL_FIELD.get(f, f) for f in wajib if not nilai.get(f)]
        kosong += [e["label"] for e in ekstra if e["wajib"] and not nilai[e["field"]]]
        opsi_salah = [e["label"] for e in ekstra
                      if e["jenis"] == "pilihan" and nilai[e["field"]] and nilai[e["field"]] not in e["opsi"]]

        if not nilai["nama"]:
            pesan = "Nama wajib diisi."
        elif kosong:
            pesan = "Wajib diisi: " + ", ".join(kosong) + "."
        elif opsi_salah:
            pesan = "Pilihan tidak valid: " + ", ".join(opsi_salah) + "."
        elif nilai["nik"] and (not nilai["nik"].isdigit() or len(nilai["nik"]) != 16):
            pesan = "NIK harus 16 digit angka" + ("." if "nik" in wajib else " (atau dikosongkan kalau belum ada).")
        elif not drive_io.siap():
            app.logger.error("DRIVE_SCRIPT_URL / DRIVE_RAHASIA belum diisi - upload berkas form %s ditolak", kunci)
            pesan = "Penyimpanan berkas belum aktif. Silakan hubungi pengelola."
        else:
            def _ada(f):
                fs = request.files.get(f)
                return bool(fs and fs.filename)
            masalah = [m for m in (
                _validasi_berkas(request.files.get(f), label, ok)
                for f, label, ok, perlu in daftar_berkas if perlu or _ada(f)
            ) if m]
            if masalah:
                pesan = " ".join(masalah) + " (Pilih ulang berkas yang bermasalah.)"
            else:
                try:
                    data = dict(nilai)
                    for field, label, _ok, perlu in daftar_berkas:
                        if not perlu and not _ada(field):
                            data[field] = ""
                            continue
                        data[field] = drive_io.upload_berkas(
                            request.files[field], nilai["nama"], f'{k["awalan_berkas"]} - {label}')
                    k["simpan"](data)
                    pesan = k["pesan_sukses"].format(nama=nilai["nama"])
                    berhasil = True
                    nilai = {}
                except (KonfigurasiBelumLengkap, berkas_umum.KonfigurasiBelumLengkap):
                    app.logger.exception("Konfigurasi form %s belum lengkap", kunci)
                    pesan = "Belum bisa menyimpan data karena pengaturan sistem belum lengkap. Silakan hubungi pengelola."
                except berkas_umum.BerkasTidakValid as e:
                    pesan = str(e)
                except Exception:
                    app.logger.exception("Gagal menyimpan form %s", kunci)
                    pesan = ("Gagal menyimpan data karena gangguan sementara - silakan coba lagi "
                             "(berkas perlu dipilih ulang).")

    return render_template("form_berkas.html", pesan=pesan, berhasil=berhasil, nilai=nilai,
                           berkas=daftar_berkas, judul_halaman=k["judul_halaman"],
                           judul_kartu=k["judul_kartu"], pengantar=k["pengantar"],
                           tombol=k["tombol"], syarat=k["syarat"], angkatan_wajib=k["angkatan_wajib"],
                           wajib=wajib, ekstra=ekstra, info=k.get("info", []))


@app.route("/wi-basic", methods=["GET", "POST"])
def wi_basic():
    return _form_berkas("wi_basic")


@app.route("/anggota", methods=["GET", "POST"])
def anggota():
    return _form_berkas("anggota")


@app.route("/resertifikasi", methods=["GET", "POST"])
def resertifikasi():
    return _form_berkas("resertifikasi")


@app.route("/admin/resertifikasi")
@perlu_login
def admin_resertifikasi():
    try:
        rows = baca_semua_resertifikasi()
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    return render_template("admin.html", rows=rows, kolom=KOLOM_RESERTIFIKASI, sheet_url=sheet_url())


@app.route("/admin/wi-basic")
@perlu_login
def admin_wi_basic():
    try:
        rows = baca_semua_wi_basic()
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    return render_template("admin.html", rows=rows, kolom=KOLOM_WI_BASIC, sheet_url=sheet_url())


@app.route("/admin/anggota")
@perlu_login
def admin_anggota():
    try:
        rows = baca_semua_anggota()
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    return render_template("admin.html", rows=rows, kolom=KOLOM_ANGGOTA, sheet_url=sheet_url())


@app.route("/admin/kepuasan")
@perlu_login
def admin_kepuasan():
    try:
        rows = baca_semua_kepuasan()
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    return render_template("admin.html", rows=rows, kolom=KOLOM_KEPUASAN, sheet_url=sheet_url())


@app.route("/login", methods=["GET", "POST"])
def login():
    pesan = ""
    if request.method == "POST":
        if request.form.get("password", "") == config.ADMIN_PASSWORD:
            session["admin_ok"] = True
            return redirect(request.args.get("next") or url_for("admin"))
        pesan = "Password salah."
    return render_template("login.html", pesan=pesan)


@app.route("/logout")
def logout():
    session.pop("admin_ok", None)
    return redirect(url_for("form"))


@app.route("/admin")
@perlu_login
def admin():
    try:
        rows = baca_semua()
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    return render_template("admin.html", rows=rows, kolom=KOLOM, sheet_url=sheet_url())


def _halaman_sheet(pesan="", jenis="ok"):
    """Halaman kelola Google Sheet. Kalau daftar tidak bisa dibaca, halaman tetap tampil dengan pesan."""
    daftar, aktif = [], ""
    try:
        daftar = daftar_sheet()
        aktif = id_aktif()
    except KonfigurasiBelumLengkap as e:
        pesan = f"{pesan} Daftar Google Sheet belum bisa dibaca: {e}".strip()
        jenis = "error"
    except Exception:
        app.logger.exception("Gagal membaca daftar Google Sheet")
        pesan = f"{pesan} Daftar Google Sheet belum bisa dibaca karena gangguan sementara.".strip()
        jenis = "error"
    return render_template("admin_sheet.html", daftar=daftar, aktif=aktif, pesan=pesan, jenis=jenis,
                           jembatan_siap=bool(config.SHEET_SCRIPT_URL and config.SHEET_RAHASIA))


@app.route("/admin/sheet")
@perlu_login
def admin_sheet():
    return _halaman_sheet()


def _baca_bagi(f):
    """Gmail yang ikut diberi akses dan jenis aksesnya. Email kosong berarti tidak ada yang dibagikan."""
    bagi_ke = f.get("bagi_ke", "").strip()
    peran = "lihat" if f.get("peran") == "lihat" else "edit"
    return bagi_ke, peran


def _ket_peran(peran):
    return "hanya lihat" if peran == "lihat" else "bisa edit"


@app.route("/admin/sheet/buat", methods=["POST"])
@perlu_login
def admin_sheet_buat():
    nama = " ".join(request.form.get("nama_sheet", "").split())
    if not 3 <= len(nama) <= 100:
        return _halaman_sheet("Nama Google Sheet harus 3 sampai 100 karakter.", "error")
    bagi_ke, peran = _baca_bagi(request.form)
    try:
        if bagi_ke:
            bagi_ke = periksa_email(bagi_ke)
        hasil = buat_sheet_baru(nama)
    except (KonfigurasiBelumLengkap, GagalSheet) as e:
        return _halaman_sheet(f"Google Sheet belum berhasil dibuat. {e}", "error")
    except Exception:
        app.logger.exception("Gagal membuat Google Sheet baru")
        return _halaman_sheet("Google Sheet belum berhasil dibuat karena gangguan sementara. Coba lagi.", "error")
    pesan = (f'Google Sheet "{nama}" sudah dibuat dan jadi sheet aktif. '
             f'Pendaftaran baru dari semua form masuk ke sana. Link: {hasil["url"]}')
    if not bagi_ke:
        return _halaman_sheet(pesan, "ok")
    try:
        bagikan_sheet(hasil["id"], bagi_ke, peran)
    except (KonfigurasiBelumLengkap, GagalSheet) as e:
        return _halaman_sheet(f"{pesan} Tapi belum bisa dibagikan ke {bagi_ke}. {e}", "error")
    except Exception:
        app.logger.exception("Gagal membagikan Google Sheet baru")
        return _halaman_sheet(f"{pesan} Tapi belum bisa dibagikan ke {bagi_ke} karena gangguan sementara.", "error")
    return _halaman_sheet(f"{pesan} Akses {_ket_peran(peran)} sudah diberikan ke {bagi_ke}.", "ok")


@app.route("/admin/sheet/bagi", methods=["POST"])
@perlu_login
def admin_sheet_bagi():
    bagi_ke, peran = _baca_bagi(request.form)
    try:
        sid = id_aktif()
        if not sid:
            raise GagalSheet("Belum ada sheet aktif.")
        bagi_ke = periksa_email(bagi_ke)
        bagikan_sheet(sid, bagi_ke, peran)
    except (KonfigurasiBelumLengkap, GagalSheet) as e:
        return _halaman_sheet(f"Akses belum bisa diberikan. {e}", "error")
    except Exception:
        app.logger.exception("Gagal membagikan sheet aktif")
        return _halaman_sheet("Akses belum bisa diberikan karena gangguan sementara. Coba lagi.", "error")
    return _halaman_sheet(f"Akses {_ket_peran(peran)} sudah diberikan ke {bagi_ke}. "
                          "Sheet aktif ini sekarang bisa dibuka Gmail tersebut.", "ok")


@app.route("/admin/sheet/aktifkan", methods=["POST"])
@perlu_login
def admin_sheet_aktifkan():
    try:
        pindah_aktif(request.form.get("id", ""))
    except (KonfigurasiBelumLengkap, GagalSheet) as e:
        return _halaman_sheet(f"Sheet aktif belum bisa diganti. {e}", "error")
    except Exception:
        app.logger.exception("Gagal mengganti sheet aktif")
        return _halaman_sheet("Sheet aktif belum bisa diganti karena gangguan sementara. Coba lagi.", "error")
    return _halaman_sheet("Sheet aktif sudah diganti. Pendaftaran baru masuk ke sheet itu.", "ok")


@app.route("/admin/sheet/tes", methods=["POST"])
@perlu_login
def admin_sheet_tes():
    try:
        periksa_jembatan()
    except (KonfigurasiBelumLengkap, GagalSheet) as e:
        return _halaman_sheet(f"Jembatan Sheet belum siap. {e}", "error")
    except Exception:
        app.logger.exception("Gagal menghubungi jembatan Sheet")
        return _halaman_sheet("Jembatan Sheet tidak bisa dihubungi sekarang.", "error")
    return _halaman_sheet("Jembatan Sheet merespons dengan benar.", "ok")


# --- Form buatan admin: satu daftar pertanyaan dengan tipe Teks, Pilihan, atau File. Dibuat dari halaman admin. ---
TIPE_PERTANYAAN = {"teks": "Teks (diketik pendaftar)", "pilihan": "Pilihan (pilih satu)",
                   "file": "File (PDF/JPG/PNG)"}
EKSTENSI_FILE = {"pdf", "jpg", "jpeg", "png"}
ACCEPT_FILE = ".pdf,.jpg,.jpeg,.png"
MAKS_PERTANYAAN = 20
MAKS_TEKS = 300
LABEL_CADANGAN = {"no", "waktu daftar"}


def _slug_kode(nama):
    return re.sub(r"[^a-z0-9]+", "-", nama.lower()).strip("-")[:40].strip("-") or "form"


def _kode_unik(nama):
    dasar = _slug_kode(nama)
    terpakai = {str(b.get("Kode", "")).strip() for b in daftar_form()}
    kode, n = dasar, 2
    while kode in terpakai:
        kode = f"{dasar}-{n}"
        n += 1
    return kode


def _kolom_tanggapan(definisi):
    """Kolom tab tanggapan: No, pertanyaan sesuai urutan, lalu Waktu Daftar."""
    return ["No"] + [p["label"] for p in definisi.get("pertanyaan", [])] + ["Waktu Daftar"]


def _definisi_dari_form(f):
    """Baca formulir builder admin. Return (nama, definisi, daftar galat)."""
    nama = " ".join(f.get("nama", "").split())
    galat = []
    if not 3 <= len(nama) <= 100:
        galat.append("Nama form harus 3 sampai 100 karakter.")
    pertanyaan = []
    for i in range(1, MAKS_PERTANYAAN + 1):
        label = " ".join(f.get(f"label_{i}", "").split())
        if not label:
            continue
        tipe = f.get(f"tipe_{i}", "teks")
        if tipe not in TIPE_PERTANYAAN:
            galat.append(f'Tipe untuk "{label}" tidak dikenal.')
            continue
        opsi = []
        if tipe == "pilihan":
            opsi = [o.strip() for o in f.get(f"opsi_{i}", "").split(",") if o.strip()]
            if len(opsi) < 2:
                galat.append(f'"{label}" perlu minimal dua pilihan, dipisah koma.')
        pertanyaan.append({"kunci": f"p{len(pertanyaan) + 1}", "label": label, "tipe": tipe,
                           "wajib": f.get(f"wajib_{i}") == "1", "opsi": opsi})
    labels = [p["label"] for p in pertanyaan]
    if not pertanyaan:
        galat.append("Tambahkan minimal satu pertanyaan.")
    if len({s.lower() for s in labels}) != len(labels):
        galat.append("Nama pertanyaan tidak boleh sama.")
    for s in labels:
        if s.lower() in LABEL_CADANGAN or len(s) > 80:
            galat.append(f'Nama "{s}" tidak boleh dipakai atau terlalu panjang (maks 80 karakter).')
    definisi = {"pengantar": f.get("pengantar", "").strip()[:1000], "pertanyaan": pertanyaan,
                "timpa": f.get("timpa") == "1"}
    return nama, definisi, galat


def _baris_builder(f=None, definisi=None):
    """Baris pertanyaan untuk formulir builder. Selalu MAKS_PERTANYAAN baris."""
    baris = []
    if f is not None:
        for i in range(1, MAKS_PERTANYAAN + 1):
            baris.append({"label": f.get(f"label_{i}", ""), "tipe": f.get(f"tipe_{i}", "teks"),
                          "wajib": f.get(f"wajib_{i}") == "1", "opsi": f.get(f"opsi_{i}", "")})
    else:
        for p in (definisi or {}).get("pertanyaan", []):
            baris.append({"label": p["label"], "tipe": p["tipe"], "wajib": p["wajib"],
                          "opsi": ", ".join(p.get("opsi", []))})
    while len(baris) < MAKS_PERTANYAAN:
        baris.append({"label": "", "tipe": "teks", "wajib": False, "opsi": ""})
    return baris


def _builder_form(kode=None):
    """Halaman buat dan ubah form (GET tampilkan, POST simpan)."""
    rec = None
    if kode:
        try:
            rec = ambil_form(kode)
        except Exception:
            app.logger.exception("Gagal membaca form %s", kode)
            return "Form belum bisa dibaca karena gangguan sementara.", 500
        if rec is None:
            abort(404)
    sid_rec = str(rec.get("ID Sheet", "") or "").strip() if rec else ""
    sheet_form_url = url_sheet(sid_rec) if sid_rec else ""
    bagi_ke, peran = _baca_bagi(request.form) if request.method == "POST" else ("", "edit")
    galat, pesan = [], ""
    if request.method == "POST":
        nama, definisi, galat = _definisi_dari_form(request.form)
        aktif = request.form.get("aktif") == "1"
        baris = _baris_builder(f=request.form)
        if not galat:
            try:
                definisi_json = json.dumps(definisi, ensure_ascii=False)
                status = "ya" if aktif else "tidak"
                if kode is None:
                    if bagi_ke:
                        bagi_ke = periksa_email(bagi_ke)
                    kode_baru = _kode_unik(nama)
                    sid = buat_sheet_form(nama, _kolom_tanggapan(definisi))
                    simpan_form(kode_baru, nama, status, definisi_json, baru=True, sheet_id=sid)
                    kode = kode_baru
                    sheet_form_url = url_sheet(sid)
                    pesan = f"Form disimpan. Google Sheet untuk form ini: {sheet_form_url}"
                    if bagi_ke:
                        try:
                            bagikan_sheet(sid, bagi_ke, peran)
                            pesan += f" Akses {_ket_peran(peran)} sudah diberikan ke {bagi_ke}."
                        except (KonfigurasiBelumLengkap, GagalSheet) as e:
                            pesan += f" Tapi belum bisa dibagikan ke {bagi_ke}: {e}"
                else:
                    simpan_form(kode, nama, status, definisi_json, baru=False)
                    pesan = "Form disimpan."
                    try:
                        pastikan_tab_tanggapan(kode, _kolom_tanggapan(definisi), sid=sid_rec or None)
                    except Exception:
                        app.logger.exception("Tab tanggapan form %s belum siap", kode)
                        pesan += " Tab tanggapan belum disiapkan; akan dibuat saat pendaftar pertama masuk."
            except (KonfigurasiBelumLengkap, GagalSheet) as e:
                galat = [str(e)]
            except Exception:
                app.logger.exception("Gagal menyimpan form")
                galat = ["Form belum bisa disimpan karena gangguan sementara. Coba lagi."]
    else:
        if rec is not None:
            nama = rec.get("Nama", "")
            aktif = str(rec.get("Aktif", "")).strip().lower() == "ya"
            definisi = json.loads(rec.get("Definisi") or "{}")
        else:
            nama, aktif, definisi = "", True, {"pengantar": "", "pertanyaan": []}
        baris = _baris_builder(definisi=definisi)
    timpa = definisi.get("timpa", True)
    pengenal = next((r["label"].strip() for r in baris if r["tipe"] == "teks" and r["label"].strip()), "")
    return render_template("admin_form_edit.html", kode=kode, nama=nama, aktif=aktif,
                           pengantar=definisi.get("pengantar", ""), baris=baris, galat=galat, pesan=pesan,
                           TIPE_PERTANYAAN=TIPE_PERTANYAAN, MAKS_PERTANYAAN=MAKS_PERTANYAAN,
                           timpa=timpa, pengenal=pengenal, sheet_form_url=sheet_form_url,
                           bagi_ke=bagi_ke, peran=peran)


def _periksa_pertanyaan(pertanyaan, nilai):
    """Periksa jawaban teks dan pilihan. Berkas (tipe File) diperiksa di _periksa_file."""
    galat = []
    for p in pertanyaan:
        if p["tipe"] == "file":
            continue
        v = nilai.get(p["kunci"], "")
        if not v:
            if p["wajib"]:
                galat.append(f'{p["label"]} wajib diisi.')
            continue
        if p["tipe"] == "pilihan" and v not in p.get("opsi", []):
            galat.append(f'Pilihan untuk {p["label"]} tidak valid.')
        elif p["tipe"] == "teks" and len(v) > MAKS_TEKS:
            galat.append(f'{p["label"]} terlalu panjang (maks {MAKS_TEKS} karakter).')
    return galat


def _periksa_file(pertanyaan):
    galat = []
    for p in pertanyaan:
        if p["tipe"] != "file":
            continue
        fs = request.files.get(p["kunci"])
        if not (fs and fs.filename):
            if p["wajib"]:
                galat.append(f'{p["label"]} wajib dilampirkan.')
            continue
        masalah = _validasi_berkas(fs, p["label"], EKSTENSI_FILE)
        if masalah:
            galat.append(masalah)
    return galat


def _pengenal_timpa(definisi):
    """Label isian Teks paling atas: pengenal pendaftar yang sama. None berarti tidak ada yang ditimpa."""
    if not definisi.get("timpa", True):
        return None
    for p in definisi.get("pertanyaan", []):
        if p["tipe"] == "teks":
            return p["label"]
    return None


# Token pengiriman sekali pakai: mencegah tanggapan dobel saat tombol diklik dua kali atau halaman dikirim ulang.
# Disimpan di memori karena server berjalan satu proses (Procfile: --workers 1).
_token_pakai = {}
_kunci_token = threading.Lock()
_BATAS_TOKEN_DETIK = 6 * 60 * 60


def _pakai_token(token):
    """True kalau token boleh diproses (lalu dicatat). False kalau token sudah dipakai atau sedang diproses."""
    sekarang = time.time()
    with _kunci_token:
        for t, waktu in list(_token_pakai.items()):
            if sekarang - waktu > _BATAS_TOKEN_DETIK:
                del _token_pakai[t]
        if token in _token_pakai:
            return False
        _token_pakai[token] = sekarang
        return True


def _lepas_token(token):
    """Dipanggil kalau pengiriman gagal, supaya pendaftar bisa mencoba lagi dengan token yang sama."""
    with _kunci_token:
        _token_pakai.pop(token, None)


@app.route("/form/<kode>", methods=["GET", "POST"])
def form_dinamis(kode):
    try:
        rec = ambil_form(kode)
    except Exception:
        app.logger.exception("Gagal membaca form %s", kode)
        return render_template("form_dinamis.html", status="galat", nama=""), 503
    if rec is None:
        return render_template("form_dinamis.html", status="tidak_ada", nama=""), 404
    nama = rec.get("Nama", "")
    if str(rec.get("Aktif", "")).strip().lower() != "ya":
        return render_template("form_dinamis.html", status="tutup", nama=nama)
    definisi = json.loads(rec.get("Definisi") or "{}")
    pertanyaan = definisi.get("pertanyaan", [])
    pesan, jenis_pesan, berhasil, nilai = "", "error", False, {}
    token = os.urandom(16).hex()
    if request.method == "POST":
        token_kiriman = request.form.get("token", "")
        if re.fullmatch(r"[0-9a-f]{32}", token_kiriman):
            token = token_kiriman
        nilai = {p["kunci"]: request.form.get(p["kunci"], "").strip() for p in pertanyaan if p["tipe"] != "file"}
        galat = _periksa_pertanyaan(pertanyaan, nilai) + _periksa_file(pertanyaan)
        ada_file = any(p["tipe"] == "file" for p in pertanyaan)
        if galat:
            pesan = " ".join(galat)
        elif ada_file and not drive_io.siap():
            app.logger.error("DRIVE_SCRIPT_URL / DRIVE_RAHASIA belum diisi - file form %s ditolak", kode)
            pesan = "Penyimpanan berkas belum aktif. Silakan hubungi pengelola."
        elif not _pakai_token(token):
            berhasil, nilai = True, {}
            pesan, jenis_pesan = "Pendaftaran ini sudah kami terima. Tidak perlu dikirim ulang.", "ok"
        else:
            try:
                nama_peserta = next((v for v in nilai.values() if v), nama)[:60]
                data = {}
                for p in pertanyaan:
                    if p["tipe"] == "file":
                        fs = request.files.get(p["kunci"])
                        if fs and fs.filename:
                            data[p["label"]] = drive_io.upload_berkas(fs, nama_peserta, f'{nama} - {p["label"]}')
                        else:
                            data[p["label"]] = ""
                    else:
                        data[p["label"]] = nilai.get(p["kunci"], "")
                hasil = tulis_tanggapan(kode, _kolom_tanggapan(definisi), data,
                                        timpa_pada=_pengenal_timpa(definisi),
                                        sid=(rec.get("ID Sheet") or "").strip() or None)
                berhasil, nilai = True, {}
                jenis_pesan = "ok"
                if hasil == "diperbarui":
                    pesan = (f'Terima kasih, data Anda untuk "{nama}" sudah kami perbarui, '
                             "menggantikan pengisian sebelumnya.")
                else:
                    pesan = f'Terima kasih, pendaftaran untuk "{nama}" sudah kami terima.'
            except (KonfigurasiBelumLengkap, berkas_umum.KonfigurasiBelumLengkap):
                _lepas_token(token)
                app.logger.exception("Konfigurasi form %s belum lengkap", kode)
                pesan = "Belum bisa menyimpan data karena pengaturan sistem belum lengkap. Silakan hubungi pengelola."
            except (berkas_umum.BerkasTidakValid, berkas_umum.GagalUpload) as e:
                _lepas_token(token)
                pesan = str(e)
            except Exception:
                _lepas_token(token)
                app.logger.exception("Gagal menyimpan form %s", kode)
                pesan = "Gagal menyimpan data karena gangguan sementara. Silakan coba lagi (berkas perlu dipilih ulang)."
    return render_template("form_dinamis.html", status="buka", nama=nama,
                           pengantar=definisi.get("pengantar", ""), pertanyaan=pertanyaan,
                           nilai=nilai, pesan=pesan, jenis=jenis_pesan, berhasil=berhasil,
                           ACCEPT_FILE=ACCEPT_FILE, token=token)


@app.route("/admin/form")
@perlu_login
def admin_form():
    try:
        daftar = daftar_form()
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    except Exception:
        app.logger.exception("Gagal membaca daftar form")
        return "Daftar form belum bisa dibaca karena gangguan sementara.", 500
    pesan, jenis = "", "ok"
    if request.args.get("hapus"):
        pesan = "Form sudah dihapus dari daftar. Tanggapan dan Google Sheet-nya tetap ada di Drive."
    if request.args.get("galat"):
        pesan, jenis = "Form belum bisa dihapus. Coba lagi.", "error"
    return render_template("admin_form.html", daftar=daftar, pesan=pesan, jenis=jenis)


@app.route("/admin/form/baru", methods=["GET", "POST"])
@perlu_login
def admin_form_baru():
    return _builder_form(None)


@app.route("/admin/form/<kode>/ubah", methods=["GET", "POST"])
@perlu_login
def admin_form_ubah(kode):
    return _builder_form(kode)


@app.route("/admin/form/<kode>/aktif", methods=["POST"])
@perlu_login
def admin_form_aktif(kode):
    try:
        rec = ambil_form(kode)
        if rec is None:
            abort(404)
        sekarang = str(rec.get("Aktif", "")).strip().lower() == "ya"
        ubah_aktif_form(kode, "tidak" if sekarang else "ya")
    except (KonfigurasiBelumLengkap, GagalSheet) as e:
        return f"Status form belum bisa diubah: {e}", 500
    return redirect(url_for("admin_form"))


@app.route("/admin/form/<kode>/hapus", methods=["POST"])
@perlu_login
def admin_form_hapus(kode):
    try:
        hapus_form(kode)
    except (KonfigurasiBelumLengkap, GagalSheet):
        return redirect(url_for("admin_form", galat=1))
    except Exception:
        app.logger.exception("Gagal menghapus form %s", kode)
        return redirect(url_for("admin_form", galat=1))
    return redirect(url_for("admin_form", hapus=1))


@app.route("/admin/form/<kode>/tanggapan")
@perlu_login
def admin_form_tanggapan(kode):
    try:
        rec = ambil_form(kode)
        if rec is None:
            abort(404)
        kolom = _kolom_tanggapan(json.loads(rec.get("Definisi") or "{}"))
        sid = (rec.get("ID Sheet") or "").strip()
        rows = baca_tanggapan(kode, kolom, sid=sid or None)
    except KonfigurasiBelumLengkap as e:
        return f"Setup Google Sheets belum selesai: {e}", 500
    return render_template("admin.html", rows=rows, kolom=kolom,
                           sheet_url=url_sheet(sid) if sid else sheet_url())


def _ip_lokal():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    ip = _ip_lokal()
    print("=" * 60)
    print("Pendaftaran Sertifikat / TMT - server berjalan")
    print(f"  Di komputer ini   : http://localhost:5000")
    print(f"  Dari HP/komputer lain (satu wifi): http://{ip}:5000")
    print("  Tekan CTRL+C untuk berhenti.")
    print("=" * 60)
    app.run(host="0.0.0.0", port=5000, debug=False)
