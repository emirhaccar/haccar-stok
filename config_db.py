import io
import re
import base64
import pandas as pd
import streamlit as st
import gspread
from PIL import Image
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

from utils import (
    simdi_damga,
    tr_kucuk,
    metin_hucre_temizle,
)

# ---------------------------------------------------------------------------
# GOOGLE SHEETS & DRIVE BAĞLANTISI
# ---------------------------------------------------------------------------
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

KARTELA_KOLONLARI = ["renk_no", "kalite_ad", "renk_adi", "gorsel_url"]
ESLESTIRME_KOLONLARI = ["boyahane", "boyahane_kodu", "renk_no"]
TOPLAR_KOLONLARI = [
    "id", "renk_no", "boyahane", "boyahane_kodu",
    "metre", "kg", "durum", "barkod",
    "ekleyen", "ekleme_tarihi", "raf_no", "konum_notu",
]
SEVKIYAT_KOLONLARI = [
    "id", "fis_no", "tarih", "firma", "renk_no",
    "metre", "kg", "top_id", "sevk_eden", "tarih_saat",
]
MUSTERI_KOLONLARI = [
    "firma_adi", "telefon", "eposta", "adres",
    "il", "ilce", "vergi_dairesi", "vergi_no",
    "portal_sifre", "portal_durum", "not",
]
KULLANICI_KOLONLARI = ["kullanici_adi", "sifre", "rol", "durum"]
KATALOG_GIRIS_KOLONLARI = ["giris_id", "tarih_saat", "firma_adi", "telefon", "kayitli_cari_durumu"]


def _secrets_den_deger_bul(aday_anahtarlar):
    for k in aday_anahtarlar:
        if k in st.secrets and str(st.secrets[k]).strip():
            return str(st.secrets[k]).strip()
    for _, v in st.secrets.items():
        if isinstance(v, dict):
            for k in aday_anahtarlar:
                if k in v and str(v[k]).strip():
                    return str(v[k]).strip()
    return ""


@st.cache_resource
def _google_baglantilari_kur():
    creds_dict = dict(st.secrets["gcp_service_account"])
    creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
    gc = gspread.authorize(creds)
    drive_service = build("drive", "v3", credentials=creds, cache_discovery=False)

    sheet_id = _secrets_den_deger_bul([
        "GOOGLE_SHEET_ID", "SHEET_ID", "SPREADSHEET_ID", "GSHEET_ID", "sheet_id", "spreadsheet_id"
    ])
    if sheet_id:
        if "docs.google.com" in sheet_id:
            m = re.search(r"/d/([a-zA-Z0-9-_]+)", sheet_id)
            if m:
                sheet_id = m.group(1)
        return gc, gc.open_by_key(sheet_id), drive_service

    sheet_adi = _secrets_den_deger_bul([
        "GOOGLE_SHEET_NAME", "SHEET_NAME", "SPREADSHEET_NAME", "GSHEET_NAME", "sheet_name", "spreadsheet_name"
    ])
    if sheet_adi:
        return gc, gc.open(sheet_adi), drive_service

    tum_dosyalar = gc.openall()
    if not tum_dosyalar:
        raise RuntimeError("Service Account ile paylaşılmış herhangi bir Google Sheets dosyası bulunamadı!")

    for aday in tum_dosyalar:
        ad_kucuk = aday.title.lower()
        if "haccar" in ad_kucuk or "stok" in ad_kucuk:
            return gc, aday, drive_service

    return gc, tum_dosyalar[0], drive_service


_gc, _sh, _drive_service = _google_baglantilari_kur()


def _sayfa_getir_veya_olustur(sayfa_adi, basliklar):
    try:
        ws = _sh.worksheet(sayfa_adi)
    except gspread.WorksheetNotFound:
        ws = _sh.add_worksheet(title=sayfa_adi, rows=1000, cols=max(15, len(basliklar) + 2))
        ws.append_row(basliklar, value_input_option="USER_ENTERED")
    return ws


ws_kartela = _sayfa_getir_veya_olustur("kartela", KARTELA_KOLONLARI)
ws_eslestirme = _sayfa_getir_veya_olustur("eslestirme", ESLESTIRME_KOLONLARI)
ws_toplar = _sayfa_getir_veya_olustur("toplar", TOPLAR_KOLONLARI)
ws_sevkiyat = _sayfa_getir_veya_olustur("sevkiyat", SEVKIYAT_KOLONLARI)
ws_musteriler = _sayfa_getir_veya_olustur("musteriler", MUSTERI_KOLONLARI)
ws_kullanicilar = _sayfa_getir_veya_olustur("kullanicilar", KULLANICI_KOLONLARI)
ws_katalog_giris = _sayfa_getir_veya_olustur("katalog_giris", KATALOG_GIRIS_KOLONLARI)
ws_kartela_gorseller = _sayfa_getir_veya_olustur("kartela_gorseller", ["gorsel_key", "parca_no", "veri"])


# ---------------------------------------------------------------------------
# TABLO BAŞLIK & VERİ OKUMA YARDIMCILARI
# ---------------------------------------------------------------------------
def kolonlari_tamamla(ws, gerekli_kolonlar):
    mevcut = ws.row_values(1)
    if not mevcut:
        ws.update("A1", [gerekli_kolonlar], value_input_option="USER_ENTERED")
        return
    eksikler = [k for k in gerekli_kolonlar if k not in mevcut]
    if eksikler:
        yeni_basliklar = mevcut + eksikler
        ws.update("A1", [yeni_basliklar], value_input_option="USER_ENTERED")


def toplar_baslik_kontrol():
    kolonlari_tamamla(ws_toplar, TOPLAR_KOLONLARI)


def sevkiyat_baslik_kontrol():
    kolonlari_tamamla(ws_sevkiyat, SEVKIYAT_KOLONLARI)


def _ws_to_df(ws, beklenen_kolonlar):
    try:
        kayitlar = ws.get_all_values()
    except Exception:
        return pd.DataFrame(columns=beklenen_kolonlar)
    if not kayitlar:
        return pd.DataFrame(columns=beklenen_kolonlar)
    basliklar = [str(b).strip() for b in kayitlar[0]]
    satirlar = kayitlar[1:]
    if not satirlar:
        df = pd.DataFrame(columns=basliklar)
    else:
        max_len = len(basliklar)
        duz_satirlar = []
        for s in satirlar:
            if len(s) < max_len:
                s = s + [""] * (max_len - len(s))
            elif len(s) > max_len:
                s = s[:max_len]
            duz_satirlar.append(s)
        df = pd.DataFrame(duz_satirlar, columns=basliklar)
    for col in beklenen_kolonlar:
        if col not in df.columns:
            df[col] = ""
    return df


@st.cache_data(ttl=25, show_spinner=False)
def kullanicilari_getir_cached():
    return _ws_to_df(ws_kullanicilar, KULLANICI_KOLONLARI)


@st.cache_data(ttl=25, show_spinner=False)
def tum_verileri_yukle():
    return {
        "kartela": _ws_to_df(ws_kartela, KARTELA_KOLONLARI),
        "eslestirme": _ws_to_df(ws_eslestirme, ESLESTIRME_KOLONLARI),
        "toplar": _ws_to_df(ws_toplar, TOPLAR_KOLONLARI),
        "sevkiyat": _ws_to_df(ws_sevkiyat, SEVKIYAT_KOLONLARI),
        "musteriler": _ws_to_df(ws_musteriler, MUSTERI_KOLONLARI),
        "kullanicilar": _ws_to_df(ws_kullanicilar, KULLANICI_KOLONLARI),
        "katalog_giris": _ws_to_df(ws_katalog_giris, KATALOG_GIRIS_KOLONLARI),
    }


def onbellegi_temizle():
    tum_verileri_yukle.clear()
    kullanicilari_getir_cached.clear()


# ---------------------------------------------------------------------------
# GOOGLE DRIVE PDF & YÜKSEK ÇÖZÜNÜRLÜKLÜ KARTELA GÖRSEL YÜKLEME / OKUMA
# ---------------------------------------------------------------------------
def pdf_drive_kaydet(pdf_bytes, dosya_adi, klasor_adi="Haccar_Ceki_Listeleri"):
    ana_klasor_id = _secrets_den_deger_bul([
        "GOOGLE_DRIVE_FOLDER_ID", "DRIVE_FOLDER_ID", "FOLDER_ID"
    ])
    hedef_klasor_id = ana_klasor_id
    try:
        q = f"name = '{klasor_adi}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        if ana_klasor_id:
            q += f" and '{ana_klasor_id}' in parents"
        sonuc = _drive_service.files().list(
            q=q, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True
        ).execute()
        dosyalar = sonuc.get("files", [])
        if dosyalar:
            hedef_klasor_id = dosyalar[0]["id"]
        else:
            k_meta = {"name": klasor_adi, "mimeType": "application/vnd.google-apps.folder"}
            if ana_klasor_id:
                k_meta["parents"] = [ana_klasor_id]
            olusan = _drive_service.files().create(
                body=k_meta, fields="id", supportsAllDrives=True
            ).execute()
            hedef_klasor_id = olusan.get("id", ana_klasor_id)
    except Exception:
        hedef_klasor_id = ana_klasor_id

    meta = {"name": dosya_adi}
    if hedef_klasor_id:
        meta["parents"] = [hedef_klasor_id]
    media = MediaIoBaseUpload(io.BytesIO(pdf_bytes), mimetype="application/pdf", resumable=False)
    yuklenen = _drive_service.files().create(
        body=meta, media_body=media, fields="id", supportsAllDrives=True
    ).execute()
    return yuklenen.get("id", "")


def _gorsel_yuksek_kalite_hazirla(img_bytes, max_kenar=2200, kalite=90):
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        if max(im.size) > max_kenar:
            im.thumbnail((max_kenar, max_kenar), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=kalite, optimize=True)
        return buf.getvalue()
    except Exception:
        return img_bytes


def kartela_gorseli_drive_yukle(img_bytes, etiket_adi):
    if not img_bytes:
        return ""

    yuksek_bytes = _gorsel_yuksek_kalite_hazirla(img_bytes, max_kenar=2200, kalite=90)

    # 1) Varsa Google Drive klasörüne orijinal yüksek çözünürlükte dene
    drive_folder_id = _secrets_den_deger_bul([
        "GOOGLE_DRIVE_FOLDER_ID", "DRIVE_FOLDER_ID", "FOLDER_ID"
    ])
    if drive_folder_id:
        try:
            dosya_adi = f"kartela_{etiket_adi}_{simdi_damga().replace(' ', '_').replace(':', '-')}.jpg"
            meta = {"name": dosya_adi, "parents": [drive_folder_id]}
            media = MediaIoBaseUpload(io.BytesIO(yuksek_bytes), mimetype="image/jpeg", resumable=False)
            yuklenen = _drive_service.files().create(
                body=meta, media_body=media, fields="id", supportsAllDrives=True
            ).execute()
            file_id = yuklenen.get("id", "")
            if file_id:
                return f"drive:{file_id}"
        except Exception:
            pass

    # 2) Drive yoksa/kota hatası varsa yüksek çözünürlüğü bozmadan 'kartela_gorseller' sayfasına parça parça kaydet
    b64_str = base64.b64encode(yuksek_bytes).decode("utf-8")
    data_uri = f"data:image/jpeg;base64,{b64_str}"
    if len(data_uri) <= 45000:
        return data_uri

    g_key = f"{etiket_adi}_{simdi_damga().replace(' ', '_').replace(':', '-')}"
    parca_boyutu = 42000
    parcalar = [b64_str[i:i + parca_boyutu] for i in range(0, len(b64_str), parca_boyutu)]
    kolonlari_tamamla(ws_kartela_gorseller, ["gorsel_key", "parca_no", "veri"])
    mevcut_satirlar = ws_kartela_gorseller.get_all_values()
    yeni_satirlar = [r for r in mevcut_satirlar if not r or str(r[0]).strip() != g_key]
    if not yeni_satirlar:
        yeni_satirlar = [["gorsel_key", "parca_no", "veri"]]
    for idx, p_veri in enumerate(parcalar):
        yeni_satirlar.append([g_key, str(idx), p_veri])
    ws_kartela_gorseller.clear()
    ws_kartela_gorseller.update("A1", yeni_satirlar, value_input_option="RAW")
    return f"sheet_img:{g_key}"


def kartela_gorsel_kolonu_guncelle(renk_no, gorsel_ref):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    tum_satirlar = ws_kartela.get_all_values()
    if len(tum_satirlar) <= 1:
        return False
    basliklar = [h.strip() for h in tum_satirlar[0]]
    renk_idx = basliklar.index("renk_no") if "renk_no" in basliklar else 0
    gorsel_idx = basliklar.index("gorsel_url") if "gorsel_url" in basliklar else 3
    hedef = str(renk_no).strip()
    for r_idx in range(1, len(tum_satirlar)):
        satir = tum_satirlar[r_idx]
        mevcut_r = str(satir[renk_idx]).strip() if len(satir) > renk_idx else ""
        if mevcut_r == hedef:
            ws_kartela.update_cell(r_idx + 1, gorsel_idx + 1, gorsel_ref)
            return True
    return False


def kalite_kartela_gorseli_guncelle(kalite_adi, gorsel_ref):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    tum_satirlar = ws_kartela.get_all_values()
    if len(tum_satirlar) <= 1:
        return 0
    basliklar = [h.strip() for h in tum_satirlar[0]]
    kalite_idx = basliklar.index("kalite_ad") if "kalite_ad" in basliklar else 1
    gorsel_idx = basliklar.index("gorsel_url") if "gorsel_url" in basliklar else 3

    hedef_temiz = tr_kucuk(str(kalite_adi).strip())
    guncellenen = 0
    for r_idx in range(1, len(tum_satirlar)):
        satir = tum_satirlar[r_idx]
        mevcut_kalite = tr_kucuk(str(satir[kalite_idx]).strip()) if len(satir) > kalite_idx else ""
        if mevcut_kalite == hedef_temiz:
            ws_kartela.update_cell(r_idx + 1, gorsel_idx + 1, gorsel_ref)
            guncellenen += 1
    return guncellenen


@st.cache_data(ttl=3600, show_spinner=False)
def drive_gorsel_bytes_getir(gorsel_ref):
    ref = str(gorsel_ref or "").strip()
    if not ref:
        return None
    if ref.startswith("data:image") and "," in ref:
        try:
            return base64.b64decode(ref.split(",", 1)[1])
        except Exception:
            return None

    if ref.startswith("sheet_img:"):
        g_key = ref.split("sheet_img:", 1)[1].strip()
        try:
            kayitlar = ws_kartela_gorseller.get_all_values()
            parcalar = []
            for r in kayitlar[1:]:
                if len(r) >= 3 and str(r[0]).strip() == g_key:
                    p_no = int(str(r[1]).strip()) if str(r[1]).strip().isdigit() else 0
                    parcalar.append((p_no, str(r[2])))
            if parcalar:
                parcalar.sort(key=lambda x: x[0])
                tam_b64 = "".join([p[1] for p in parcalar])
                return base64.b64decode(tam_b64)
        except Exception:
            return None
        return None

    file_id = ""
    if ref.startswith("drive:"):
        file_id = ref.split("drive:", 1)[1].strip()
    else:
        m = re.search(r"/d/([a-zA-Z0-9_-]{15,})", ref) or re.search(r"[?&]id=([a-zA-Z0-9_-]{15,})", ref)
        if m:
            file_id = m.group(1)

    if file_id:
        try:
            req = _drive_service.files().get_media(fileId=file_id, supportsAllDrives=True)
            buf = io.BytesIO()
            downloader = MediaIoBaseDownload(buf, req)
            done = False
            while not done:
                _, done = downloader.next_chunk()
            return buf.getvalue()
        except Exception:
            return None
    return None


# ---------------------------------------------------------------------------
# MÜŞTERİ SEÇİCİ & KAYIT BİLEŞENLERİ (VARSAYILAN BOŞ AÇILIR)
# ---------------------------------------------------------------------------
def musteri_secici_bileseni(
    df_musteriler,
    df_sevkiyat,
    key_prefix,
    etiket="Müşteri / Firma Seçin veya Adını Yazın",
    varsayilan_firma="",
):
    mevcut_isimler = []
    detay_haritasi = {}

    if not df_musteriler.empty and "firma_adi" in df_musteriler.columns:
        for _, r in df_musteriler.iterrows():
            f_ad = metin_hucre_temizle(r.get("firma_adi", ""))
            if f_ad:
                mevcut_isimler.append(f_ad)
                detay_haritasi[tr_kucuk(f_ad)] = {
                    k: metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI
                }

    if not df_sevkiyat.empty and "firma" in df_sevkiyat.columns:
        for f_raw in df_sevkiyat["firma"].dropna().unique():
            f_ad = metin_hucre_temizle(f_raw)
            if f_ad and tr_kucuk(f_ad) not in detay_haritasi:
                mevcut_isimler.append(f_ad)
                detay_haritasi[tr_kucuk(f_ad)] = {"firma_adi": f_ad}

    varsayilan_temiz = metin_hucre_temizle(varsayilan_firma)
    if varsayilan_temiz and tr_kucuk(varsayilan_temiz) not in detay_haritasi:
        mevcut_isimler.append(varsayilan_temiz)
        detay_haritasi[tr_kucuk(varsayilan_temiz)] = {"firma_adi": varsayilan_temiz}

    mevcut_isimler = sorted(list(dict.fromkeys(mevcut_isimler)))
    secenekler = ["➕ Yeni Müşteri Yaz..."] + mevcut_isimler

    varsayilan_idx = None
    if varsayilan_temiz:
        for i, s_ad in enumerate(secenekler):
            if tr_kucuk(s_ad) == tr_kucuk(varsayilan_temiz):
                varsayilan_idx = i
                break

    secim = st.selectbox(
        etiket,
        secenekler,
        index=varsayilan_idx,
        placeholder="Müşteri adını yazarak arayın veya seçin...",
        key=f"{key_prefix}_mus_sel",
    )

    if not secim:
        return "", False, {}

    if secim == "➕ Yeni Müşteri Yaz...":
        yeni_ad = st.text_input("Yeni Müşteri / Firma Adı", key=f"{key_prefix}_yeni_mus_ad").strip()
        yeni_tel = st.text_input("WhatsApp Telefon No (Opsiyonel)", key=f"{key_prefix}_yeni_mus_tel").strip()
        return yeni_ad, True, {"firma_adi": yeni_ad, "telefon": yeni_tel}

    detay = detay_haritasi.get(tr_kucuk(secim), {"firma_adi": secim})
    return secim, False, detay


def yeni_musteri_sisteme_kaydet(df_musteriler, firma_adi, detay_sozluk=None, ekleyen=""):
    ad_temiz = metin_hucre_temizle(firma_adi)
    if not ad_temiz:
        return False
    mevcutlar = set()
    if not df_musteriler.empty and "firma_adi" in df_musteriler.columns:
        mevcutlar = {tr_kucuk(metin_hucre_temizle(x)) for x in df_musteriler["firma_adi"].tolist() if metin_hucre_temizle(x)}
    if tr_kucuk(ad_temiz) in mevcutlar:
        return False

    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
    d = detay_sozluk or {}
    not_metni = metin_hucre_temizle(d.get("not", ""))
    if not not_metni and ekleyen:
        not_metni = f"Sevkiyatta eklendi ({ekleyen})"

    satir = [
        ad_temiz,
        metin_hucre_temizle(d.get("telefon", "")),
        metin_hucre_temizle(d.get("eposta", "")),
        metin_hucre_temizle(d.get("adres", "")),
        metin_hucre_temizle(d.get("il", "")),
        metin_hucre_temizle(d.get("ilce", "")),
        metin_hucre_temizle(d.get("vergi_dairesi", "")),
        metin_hucre_temizle(d.get("vergi_no", "")),
        metin_hucre_temizle(d.get("portal_sifre", "")),
        metin_hucre_temizle(d.get("portal_durum", "")),
        not_metni,
    ]
    ws_musteriler.append_row(satir, value_input_option="USER_ENTERED")
    return True
