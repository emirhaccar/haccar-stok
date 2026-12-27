import streamlit as st
import pandas as pd
import io
import json
import re
import time
import urllib.request
from PIL import Image, ImageOps
import gspread
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload

from utils import simdi_damga, tr_kucuk, musteri_telefon_bul

KARTELA_KOLONLARI = ["renk_no", "kalite_ad", "renk_adi", "gorsel_url"]
MUSTERI_KOLONLARI = [    "firma_adi", "telefon", "eposta", "adres", "il", "ilce",
    "vergi_dairesi", "vergi_no", "not", "portal_sifre", "portal_durum"]
TOPLAR_KOLONLARI = ["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum", "barkod", "ekleyen", "ekleme_tarihi", "raf_no", "konum_notu"]
SEVKIYAT_KOLONLARI = ["id", "fis_no", "tarih", "firma", "renk_no", "metre", "kg", "top_id", "sevk_eden", "islem_zamani"]
KULLANICI_KOLONLARI = ["kullanici_adi", "sifre", "rol", "durum"]
KATALOG_GIRIS_KOLONLARI = ["giris_id", "tarih_saat", "firma_adi", "telefon", "kayitli_cari_durumu"]


def kolonlari_tamamla(ws, beklenen_kolonlar):
    basliklar = ws.row_values(1)
    if not basliklar:
        ws.append_row(beklenen_kolonlar, value_input_option="USER_ENTERED")
    else:
        eksikler = [k for k in beklenen_kolonlar if k not in basliklar]
        if eksikler:
            if ws.col_count < len(basliklar) + len(eksikler):
                ws.resize(cols=len(basliklar) + len(eksikler))
            for idx, k in enumerate(eksikler, start=len(basliklar) + 1):
                ws.update_cell(1, idx, k)


@st.cache_resource
def baglan_google():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    if "gcp_json_raw" in st.secrets:
        bilgi = json.loads(st.secrets["gcp_json_raw"])
    else:
        bilgi = dict(st.secrets["gcp_service_account"])
    if "private_key" in bilgi:
        pk = str(bilgi["private_key"]).replace("\\n", "\n").strip()
        bilgi["private_key"] = pk + "\n" if not pk.endswith("\n") else pk
    creds = Credentials.from_service_account_info(bilgi, scopes=scopes)
    client = gspread.authorize(creds)
    drive_service = build("drive", "v3", credentials=creds)

    sh = client.open("Isletme_Stok_DB")
    mevcut_sayfalar = {ws.title: ws for ws in sh.worksheets()}

    ws_kartela = mevcut_sayfalar["kartela"]
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)

    ws_eslestirme = mevcut_sayfalar["eslestirme"]
    ws_toplar = mevcut_sayfalar["toplar"]
    kolonlari_tamamla(ws_toplar, TOPLAR_KOLONLARI)
    ws_sevkiyat = mevcut_sayfalar["sevkiyatlar"]

    if "musteriler" in mevcut_sayfalar:
        ws_musteriler = mevcut_sayfalar["musteriler"]
        kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
    else:
        ws_musteriler = sh.add_worksheet(title="musteriler", rows=1000, cols=len(MUSTERI_KOLONLARI))
        ws_musteriler.append_row(MUSTERI_KOLONLARI, value_input_option="USER_ENTERED")

    if "kullanicilar" in mevcut_sayfalar:
        ws_kullanicilar = mevcut_sayfalar["kullanicilar"]
        kolonlari_tamamla(ws_kullanicilar, KULLANICI_KOLONLARI)
    else:
        ws_kullanicilar = sh.add_worksheet(title="kullanicilar", rows=200, cols=len(KULLANICI_KOLONLARI))
        ws_kullanicilar.append_row(KULLANICI_KOLONLARI, value_input_option="USER_ENTERED")
        varsayilan_sifre = str(st.secrets.get("APP_PASSWORD", "1234")).strip()
        ws_kullanicilar.append_row(["Emir", varsayilan_sifre, "Admin", "Aktif"], value_input_option="USER_ENTERED")

    if "katalog_girisleri" in mevcut_sayfalar:
        ws_katalog_giris = mevcut_sayfalar["katalog_girisleri"]
        kolonlari_tamamla(ws_katalog_giris, KATALOG_GIRIS_KOLONLARI)
    else:
        ws_katalog_giris = sh.add_worksheet(title="katalog_girisleri", rows=2000, cols=len(KATALOG_GIRIS_KOLONLARI))
        ws_katalog_giris.append_row(KATALOG_GIRIS_KOLONLARI, value_input_option="USER_ENTERED")

    return sh, drive_service, ws_kartela, ws_eslestirme, ws_toplar, ws_sevkiyat, ws_musteriler, ws_kullanicilar, ws_katalog_giris


try:
    sh, drive_service, ws_kartela, ws_eslestirme, ws_toplar, ws_sevkiyat, ws_musteriler, ws_kullanicilar, ws_katalog_giris = baglan_google()
except Exception as e:
    st.error(f"Google Bağlantı Hatası: {type(e).__name__} — {str(e)}")
    st.stop()


def toplar_baslik_kontrol():
    if st.session_state.get("toplar_baslik_ok"):
        return
    kolonlari_tamamla(ws_toplar, TOPLAR_KOLONLARI)
    st.session_state["toplar_baslik_ok"] = True


def sevkiyat_baslik_kontrol():
    if st.session_state.get("svk_baslik_ok"):
        return
    kolonlari_tamamla(ws_sevkiyat, SEVKIYAT_KOLONLARI)
    st.session_state["svk_baslik_ok"] = True


def drive_klasor_bul_veya_olustur(klasor_adi):
    sorgu = f"name='{klasor_adi}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    sonuc = drive_service.files().list(q=sorgu, spaces="drive", fields="files(id, name)").execute()
    klasorler = sonuc.get("files", [])
    if klasorler:
        return klasorler[0]["id"]
    klasor_meta = {"name": klasor_adi, "mimeType": "application/vnd.google-apps.folder"}
    yeni_klasor = drive_service.files().create(body=klasor_meta, fields="id").execute()
    return yeni_klasor.get("id")


def kartela_gorseli_drive_yukle(image_bytes, renk_no):
    klasor_id = drive_klasor_bul_veya_olustur("Haccar_Kartela_Gorselleri")
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)
    img.thumbnail((900, 900))
    if img.mode in ("RGBA", "P", "LA"):
        arka_plan = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        arka_plan.paste(img, mask=img.split()[-1])
        img = arka_plan
    elif img.mode != "RGB":
        img = img.convert("RGB")

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    buf.seek(0)

    temiz_r = "".join([c if c.isalnum() or c in ("-", "_") else "_" for c in str(renk_no).strip()])
    dosya_adi = f"kartela_{temiz_r}.jpg"
    dosya_sorgu = f"name='{dosya_adi}' and '{klasor_id}' in parents and trashed=false"
    mevcut = drive_service.files().list(q=dosya_sorgu, spaces="drive", fields="files(id)").execute().get("files", [])

    media = MediaIoBaseUpload(buf, mimetype="image/jpeg", resumable=True)
    if mevcut:
        dosya_id = mevcut[0]["id"]
        drive_service.files().update(fileId=dosya_id, media_body=media, fields="id").execute()
    else:
        dosya_meta = {"name": dosya_adi, "parents": [klasor_id]}
        olusan = drive_service.files().create(body=dosya_meta, media_body=media, fields="id").execute()
        dosya_id = olusan.get("id")

    try:
        drive_service.permissions().create(
            fileId=dosya_id,
            body={"type": "anyone", "role": "reader"},
            fields="id"
        ).execute()
    except Exception:
        pass

    return f"drive:{dosya_id}"


@st.cache_data(ttl=600, show_spinner=False)
def drive_gorsel_bytes_getir(gorsel_ref):
    ref = str(gorsel_ref or "").strip()
    if not ref:
        return None
    try:
        if ref.startswith("drive:"):
            file_id = ref.split("drive:", 1)[1].strip()
            return drive_service.files().get_media(fileId=file_id).execute()
        if "drive.google.com" in ref:
            m = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", ref) or re.search(r"/d/([a-zA-Z0-9_-]+)", ref)
            if m:
                return drive_service.files().get_media(fileId=m.group(1)).execute()
        if ref.startswith("http://") or ref.startswith("https://"):
            req = urllib.request.Request(ref, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                return resp.read()
    except Exception:
        return None
    return None


def kartela_gorsel_kolonu_guncelle(renk_no, gorsel_ref):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    tum = ws_kartela.get_all_values()
    if len(tum) <= 1:
        return False
    baslik = tum[0]
    r_idx = baslik.index("renk_no") if "renk_no" in baslik else 0
    g_idx = baslik.index("gorsel_url") if "gorsel_url" in baslik else len(baslik) - 1
    for satir_no, row in enumerate(tum[1:], start=2):
        if len(row) > r_idx and str(row[r_idx]).strip() == str(renk_no).strip():
            ws_kartela.update_cell(satir_no, g_idx + 1, gorsel_ref)
            return True
    return False


def pdf_drive_kaydet(pdf_bytes, dosya_adi):
    klasor_id = drive_klasor_bul_veya_olustur("Haccar_Ceki_Listeleri")
    dosya_sorgu = f"name='{dosya_adi}' and '{klasor_id}' in parents and trashed=false"
    mevcut_dosyalar = drive_service.files().list(q=dosya_sorgu, spaces="drive", fields="files(id)").execute().get("files", [])

    media = MediaIoBaseUpload(io.BytesIO(pdf_bytes), mimetype="application/pdf", resumable=True)
    if mevcut_dosyalar:
        dosya_id = mevcut_dosyalar[0]["id"]
        guncel = drive_service.files().update(fileId=dosya_id, media_body=media, fields="id, webViewLink").execute()
        return guncel.get("webViewLink", "")
    else:
        dosya_meta = {"name": dosya_adi, "parents": [klasor_id]}
        olusan = drive_service.files().create(body=dosya_meta, media_body=media, fields="id, webViewLink").execute()
        return olusan.get("webViewLink", "")


@st.cache_data(ttl=120, show_spinner=False)
def tum_verileri_yukle():
    sayfalar = {
        "kartela": (ws_kartela, KARTELA_KOLONLARI),
        "eslestirme": (ws_eslestirme, ["boyahane", "boyahane_kodu", "renk_no"]),
        "toplar": (ws_toplar, TOPLAR_KOLONLARI),
        "sevkiyat": (ws_sevkiyat, SEVKIYAT_KOLONLARI),
        "musteriler": (ws_musteriler, MUSTERI_KOLONLARI),
        "kullanicilar": (ws_kullanicilar, KULLANICI_KOLONLARI),
        "katalog_giris": (ws_katalog_giris, KATALOG_GIRIS_KOLONLARI),
    }
    sonuc = {}
    for ad, (ws, kolonlar) in sayfalar.items():
        for deneme in range(4):
            try:
                tum_satirlar = ws.get_all_values()
                if len(tum_satirlar) <= 1:
                    df = pd.DataFrame(columns=kolonlar)
                else:
                    basliklar = tum_satirlar[0]
                    veri_satirlari = [
                        r + [""] * (len(basliklar) - len(r)) if len(r) < len(basliklar) else r[:len(basliklar)]
                        for r in tum_satirlar[1:]
                    ]
                    df = pd.DataFrame(veri_satirlari, columns=basliklar)
                    for k in kolonlar:
                        if k not in df.columns:
                            df[k] = ""
                sonuc[ad] = df
                break
            except Exception as e:
                if deneme == 3:
                    raise e
                time.sleep(3 * (deneme + 1))
    return sonuc


@st.cache_data(ttl=120, show_spinner=False)
def kullanicilari_getir_cached():
    satirlar = ws_kullanicilar.get_all_values()
    if len(satirlar) <= 1:
        varsayilan_sifre = str(st.secrets.get("APP_PASSWORD", "1234")).strip()
        ws_kullanicilar.append_row(["Emir", varsayilan_sifre, "Admin", "Aktif"], value_input_option="USER_ENTERED")
        return pd.DataFrame([{"kullanici_adi": "Emir", "sifre": varsayilan_sifre, "rol": "Admin", "durum": "Aktif"}])
    baslik = satirlar[0]
    veri = [r + [""] * (len(baslik) - len(r)) if len(r) < len(baslik) else r[:len(baslik)] for r in satirlar[1:]]
    df = pd.DataFrame(veri, columns=baslik)
    for k in KULLANICI_KOLONLARI:
        if k not in df.columns:
            df[k] = ""
    return df


def onbellegi_temizle():
    tum_verileri_yukle.clear()
    kullanicilari_getir_cached.clear()


def musteri_portal_sifre_kaydet(firma_adi, yeni_sifre):
    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
    tum = ws_musteriler.get_all_values()
    if len(tum) <= 1:
        return False
    baslik = tum[0]
    f_idx = baslik.index("firma_adi") if "firma_adi" in baslik else 0
    s_idx = baslik.index("portal_sifre") if "portal_sifre" in baslik else len(baslik) - 1
    hedef = tr_kucuk(str(firma_adi).strip())
    for satir_no, row in enumerate(tum[1:], start=2):
        if len(row) > f_idx and tr_kucuk(str(row[f_idx]).strip()) == hedef:
            ws_musteriler.update_cell(satir_no, s_idx + 1, str(yeni_sifre).strip())
            tum_verileri_yukle.clear()
            return True
    return False


def katalog_giris_log_yaz(firma_temiz, tel_temiz, durum_metni):
    kolonlari_tamamla(ws_katalog_giris, KATALOG_GIRIS_KOLONLARI)
    mevcut_girisler = ws_katalog_giris.get_all_values()
    yeni_giris_id = 1
    if len(mevcut_girisler) > 1:
        idler = [int(r[0]) for r in mevcut_girisler[1:] if len(r) > 0 and str(r[0]).strip().isdigit()]
        if idler:
            yeni_giris_id = max(idler) + 1
    ws_katalog_giris.append_row(
        [str(yeni_giris_id), simdi_damga(), firma_temiz, tel_temiz, durum_metni],
        value_input_option="USER_ENTERED"
    )
    tum_verileri_yukle.clear()


def yeni_musteri_sisteme_kaydet(df_musteriler, firma_adi, detay_dict, aktif_kullanici):
    temiz_ad = str(firma_adi or "").strip()
    if not temiz_ad or not detay_dict.get("kaydet_onay", False):
        return False
    mevcut_m = {tr_kucuk(str(x).strip()) for x in df_musteriler["firma_adi"].dropna().tolist()} if not df_musteriler.empty else set()
    if tr_kucuk(temiz_ad) in mevcut_m:
        return False
    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
    ws_musteriler.append_row([
        temiz_ad,
        str(detay_dict.get("telefon", "")).strip(),
        str(detay_dict.get("eposta", "")).strip(),
        str(detay_dict.get("adres", "")).strip(),
        str(detay_dict.get("il", "")).strip(),
        str(detay_dict.get("ilce", "")).strip(),
        str(detay_dict.get("vergi_dairesi", "")).strip(),
        str(detay_dict.get("vergi_no", "")).strip(),
        f"Ekleyen: {aktif_kullanici}",
        ""
    ], value_input_option="USER_ENTERED")
    return True


def musteri_secici_bileseni(df_musteriler, df_sevkiyat, key_prefix, etiket="Müşteri / Firma Seçin veya Adını Yazın", varsayilan_firma=""):
    kayitli_set = {str(x).strip() for x in df_musteriler["firma_adi"].dropna().tolist() if str(x).strip()} if not df_musteriler.empty else set()
    kayitli_kucuk = {tr_kucuk(x) for x in kayitli_set}
    gecmis_set = {str(x).strip() for x in df_sevkiyat["firma"].dropna().tolist() if str(x).strip()} if not df_sevkiyat.empty else set()
    tum_firmalar = sorted(list(kayitli_set | gecmis_set))

    secenekler = tum_firmalar
    baslangic_idx = secenekler.index(varsayilan_firma) if varsayilan_firma in secenekler else None

    secim = st.selectbox(
        etiket,
        options=secenekler,
        index=baslangic_idx,
        placeholder="Müşteri adını yazın veya listeden seçin...",
        accept_new_options=True,
        key=f"{key_prefix}_select"
    )

    girilen_firma = str(secim or "").strip()
    if not girilen_firma:
        return "", False, {"kaydet_onay": False, "telefon": "", "adres": "", "il": "", "ilce": "", "eposta": "", "vergi_dairesi": "", "vergi_no": ""}

    if tr_kucuk(girilen_firma) not in kayitli_kucuk:
        st.warning(f"🆕 **'{girilen_firma}'** sistemde kayıtlı değil. Yeni müşteri olarak eklensin mi?")
        ekle_karar = st.radio(
            "Yeni müşteri kaydı",
            ["✅ Evet, yeni müşteri olarak sisteme eklensin", "❌ Hayır, müşteri listesine ekleme"],
            horizontal=True,
            label_visibility="collapsed",
            key=f"{key_prefix}_yeni_onay"
        )
        kaydet_onay = ekle_karar.startswith("✅")
        if kaydet_onay:
            yc1, yc2 = st.columns(2)
            with yc1:
                yeni_tel = st.text_input("Telefon / WhatsApp No (Opsiyonel)", key=f"{key_prefix}_yeni_tel").strip()
                yeni_il = st.text_input("İl (Opsiyonel)", key=f"{key_prefix}_yeni_il").strip()
            with yc2:
                yeni_adres = st.text_input("Açık Adres (Zarf için - Opsiyonel)", key=f"{key_prefix}_yeni_adres").strip()
                yeni_ilce = st.text_input("İlçe (Opsiyonel)", key=f"{key_prefix}_yeni_ilce").strip()
            return girilen_firma, True, {
                "kaydet_onay": True,
                "telefon": yeni_tel,
                "adres": yeni_adres,
                "il": yeni_il,
                "ilce": yeni_ilce,
                "eposta": "",
                "vergi_dairesi": "",
                "vergi_no": ""
            }
        return girilen_firma, False, {"kaydet_onay": False, "telefon": "", "adres": "", "il": "", "ilce": "", "eposta": "", "vergi_dairesi": "", "vergi_no": ""}

    mevcut_tel = musteri_telefon_bul(df_musteriler, girilen_firma)
    return girilen_firma, False, {"kaydet_onay": False, "telefon": mevcut_tel, "adres": "", "il": "", "ilce": "", "eposta": "", "vergi_dairesi": "", "vergi_no": ""}
