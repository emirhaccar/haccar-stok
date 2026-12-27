import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
from datetime import datetime
import difflib
import io
import json
import os
import re
import time
import base64
import urllib.request
from PIL import Image, ImageOps, ImageDraw, ImageFont
from fpdf import FPDF
import gspread
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from google import genai
from google.genai import types

st.set_page_config(
    page_title="Haccar Tekstil | Stok & Sevkiyat",
    layout="wide",
    initial_sidebar_state="auto"
)

# Mobil tam ekran uyumlu buton ve sol menü CSS düzenlemesi
st.markdown("""
<style>
    .block-container {
        padding-left: 1rem !important;
        padding-right: 1rem !important;
        max-width: 100% !important;
    }
    div[data-testid="stDataEditor"] td, div[data-testid="stDataFrame"] td {
        padding-top: 6px !important;
        padding-bottom: 6px !important;
        font-size: 14px !important;
    }
    button[kind="primary"], button[kind="secondary"], div[data-testid="stDownloadButton"] button {
        height: 44px !important;
        min-height: 44px !important;
        font-size: 14px !important;
        padding-left: 8px !important;
        padding-right: 8px !important;
        white-space: nowrap !important;
        width: 100% !important;
    }
    div[data-testid="stColumn"] iframe {
        display: block !important;
        margin: 0 !important;
        padding: 0 !important;
    }
    div[data-testid="stElementContainer"]:has(iframe) {
        margin-bottom: 0 !important;
    }
    section[data-testid="stSidebar"] div[role="radiogroup"] label {
        padding: 10px 12px !important;
        border-radius: 8px !important;
        margin-bottom: 4px !important;
        font-size: 15px !important;
        font-weight: 500 !important;
    }
    @media (max-width: 768px) {
        div[data-testid="stHorizontalBlock"]:has(button):not(:has(input)):not(:has(div[data-baseweb="select"])),
        div[data-testid="stHorizontalBlock"]:has(iframe) {
            display: flex !important;
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            align-items: stretch !important;
            gap: 8px !important;
            width: 100% !important;
        }
        div[data-testid="stHorizontalBlock"]:has(button):not(:has(input)):not(:has(div[data-baseweb="select"])) > div[data-testid="stColumn"],
        div[data-testid="stHorizontalBlock"]:has(iframe) > div[data-testid="stColumn"] {
            flex: 1 1 48% !important;
            width: 48% !important;
            min-width: 0 !important;
            max-width: 50% !important;
        }
    }
</style>
""", unsafe_allow_html=True)

KARTELA_KOLONLARI = ["renk_no", "kalite_ad", "renk_adi", "gorsel_url"]
MUSTERI_KOLONLARI = ["firma_adi", "telefon", "eposta", "adres", "il", "ilce", "vergi_dairesi", "vergi_no", "not", "portal_sifre"]
TOPLAR_KOLONLARI = ["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum", "barkod", "ekleyen", "ekleme_tarihi", "raf_no", "konum_notu"]
SEVKIYAT_KOLONLARI = ["id", "fis_no", "tarih", "firma", "renk_no", "metre", "kg", "top_id", "sevk_eden", "islem_zamani"]
KULLANICI_KOLONLARI = ["kullanici_adi", "sifre", "rol", "durum"]
KATALOG_GIRIS_KOLONLARI = ["giris_id", "tarih_saat", "firma_adi", "telefon", "kayitli_cari_durumu"]

# --- 1. GOOGLE SHEETS & DRIVE BAĞLANTISI ---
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

def simdi_damga():
    return datetime.now().strftime("%d.%m.%Y %H:%M")

def sayi_temizle(val):
    try:
        if pd.isna(val) or str(val).strip() == "":
            return 0.0
        if isinstance(val, (int, float)):
            return round(float(val), 2)
        s = str(val).strip()
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        return round(float(s), 2)
    except Exception:
        return 0.0

def tr_sayi_yaz(val):
    return f"{sayi_temizle(val):.2f}".replace(".", ",")

def tr_kucuk(metin):
    return str(metin).replace("İ", "i").replace("I", "ı").lower()

def metin_hucre_temizle(val):
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if s.lower() in ("nan", "none", "nat"):
        return ""
    if s.endswith(".0") and s[:-2].replace(" ", "").isdigit():
        s = s[:-2]
    return s

def barkod_temizle(val):
    return metin_hucre_temizle(val).replace(" ", "").upper()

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

def onbellegi_temizle():
    tum_verileri_yukle.clear()
    kullanicilari_getir_cached.clear()

# --- KESİN TELEFON + AKILLI ŞİRKET ADI + MÜŞTERİ PORTAL ŞİFRESİ DOĞRULAMA ---
def telefon_son10_temizle(tel):
    rakamlar = re.sub(r"\D", "", str(tel or ""))
    if rakamlar.startswith("0090") and len(rakamlar) >= 14:
        rakamlar = rakamlar[4:]
    elif rakamlar.startswith("90") and len(rakamlar) == 12:
        rakamlar = rakamlar[2:]
    elif rakamlar.startswith("0") and len(rakamlar) == 11:
        rakamlar = rakamlar[1:]
    return rakamlar

def tr_gsm_gecerli_mi(tel):
    ham_rakam = re.sub(r"\D", "", str(tel or ""))
    if len(ham_rakam) < 10:
        return False, "Lütfen en az 10 haneli geçerli bir telefon numarası girin (Örn: 0532 XXX XX XX)."

    temiz_str = str(tel or "").strip()
    if (temiz_str.startswith("+") and not temiz_str.startswith("+90")) or (ham_rakam.startswith("00") and not ham_rakam.startswith("0090")):
        if 10 <= len(ham_rakam) <= 15 and len(set(ham_rakam[-8:])) >= 3:
            return True, ""
        return False, "Lütfen geçerli bir uluslararası telefon numarası girin."

    son10 = telefon_son10_temizle(tel)
    if len(son10) != 10:
        return False, "Telefon numarası 10 veya 11 haneli olmalıdır (Örn: 0532 123 45 67)."

    if not (son10.startswith(("50", "51", "52", "53", "54", "55", "56")) or son10[0] in ("2", "3", "4")):
        return False, "Lütfen geçerli bir Türkiye GSM (05XX) veya sabit iş telefonu numarası girin."

    son7 = son10[3:]
    if len(set(son7)) <= 2 or son7 in ("1234567", "2345678", "3456789", "7654321", "9876543", "0000000", "1111111"):
        return False, "Lütfen gerçek ve aktif kullanılan bir telefon numarası girin."

    return True, ""

def firma_cekirdek_normalize(ad):
    s = tr_kucuk(str(ad or "").strip())
    s = re.sub(r"[^\w\sçğıöşü]", " ", s)
    ekler = {
        "tekstil", "sanayi", "san", "ticaret", "tic", "limited", "ltd", "sirketi", "şirketi",
        "sti", "şti", "anonim", "as", "aş", "konfeksiyon", "giyim", "kumas", "kumaş",
        "dokuma", "ipek", "moda", "triko", "ic", "iç", "dis", "dış", "pazarlama", "paz",
        "ithalat", "ihracat", "ve", "grup", "group", "holding", "insaat", "inşaat", "orgu", "örgü"
    }
    kelimeler = [k for k in s.split() if k not in ekler and len(k) > 1]
    return " ".join(kelimeler) if kelimeler else " ".join(s.split())

def akilli_firma_benzerlik_skoru(girilen_firma, kayit_firma):
    hedef_tam = tr_kucuk(str(girilen_firma or "").strip())
    kayit_tam = tr_kucuk(str(kayit_firma or "").strip())
    hedef_cek = firma_cekirdek_normalize(girilen_firma)
    kayit_cek = firma_cekirdek_normalize(kayit_firma)

    if not hedef_tam or not kayit_tam:
        return 0.0
    if hedef_tam == kayit_tam or (hedef_cek and hedef_cek == kayit_cek):
        return 1.0

    skorlar = [difflib.SequenceMatcher(None, hedef_tam, kayit_tam).ratio()]
    if hedef_cek and kayit_cek:
        skorlar.append(difflib.SequenceMatcher(None, hedef_cek, kayit_cek).ratio())
        if len(hedef_cek) >= 4 and len(kayit_cek) >= 4:
            if hedef_cek in kayit_cek or kayit_cek in hedef_cek:
                skorlar.append(0.88)
        h_set = set(hedef_cek.split())
        k_set = set(kayit_cek.split())
        if h_set and k_set and (h_set & k_set):
            ortak_oran = len(h_set & k_set) / min(len(h_set), len(k_set))
            if ortak_oran >= 0.5:
                skorlar.append(0.84)

    return max(skorlar)

def akilli_cari_dogrula(df_musteriler, girilen_firma, girilen_tel):
    """
    ZORUNLU ÇİFT DOĞRULAMA + ŞİFRE KONTROLÜ:
    Dönüş: (dogrulandi_mi, eslesen_cari_adi, kayitli_portal_sifre, mesaj)
    """
    if df_musteriler.empty:
        return False, "", "", "Sistemde kayıtlı müşteri listesi bulunamadı."

    hedef_tel10 = telefon_son10_temizle(girilen_tel)
    if len(hedef_tel10) < 10:
        return False, "", "", "Geçerli bir 10 haneli telefon numarası girilmelidir."

    en_iyi_cari = ""
    en_iyi_skor = 0.0
    en_iyi_sifre = ""
    tel_bulundu_ama_firma_uyumsuz = False

    for _, r in df_musteriler.iterrows():
        kayit_firma = metin_hucre_temizle(r.get("firma_adi", ""))
        kayit_tel10 = telefon_son10_temizle(r.get("telefon", ""))
        if not kayit_firma or len(kayit_tel10) < 10:
            continue

        if hedef_tel10 == kayit_tel10:
            benzerlik = akilli_firma_benzerlik_skoru(girilen_firma, kayit_firma)
            if benzerlik >= 0.65:
                if benzerlik > en_iyi_skor:
                    en_iyi_skor = benzerlik
                    en_iyi_cari = kayit_firma
                    en_iyi_sifre = metin_hucre_temizle(r.get("portal_sifre", ""))
            else:
                tel_bulundu_ama_firma_uyumsuz = True

    if en_iyi_cari:
        return True, en_iyi_cari, en_iyi_sifre, f"Tel + Firma Eşleşti (%{int(en_iyi_skor * 100)})"

    if tel_bulundu_ama_firma_uyumsuz:
        return False, "", "", "Girdiğiniz telefon numarası ile şirket ismi birbirini tutmuyor! Lütfen sistemde kayıtlı şirket adınızı girin."

    return False, "", "", "Girdiğiniz telefon numarası ve şirket ismi sistemdeki kayıtlarımızla uyuşmuyor. Erişim reddedildi."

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

# --- MÜŞTERİ CANLI STOK KATALOĞU PORTALI (?musteri=1 - ZORUNLU TEL + FİRMA + KENDİ ŞİFRESİ) ---
def musteri_katalog_portali_ciz():
    veriler_m = tum_verileri_yukle()
    df_k = veriler_m["kartela"].copy()
    df_t = veriler_m["toplar"].copy()
    df_m = veriler_m["musteriler"].copy()

    st.markdown("""
    <div style="background: linear-gradient(135deg, #122644 0%, #1d4ed8 100%); padding: 20px 24px; border-radius: 14px; color: white; margin-bottom: 16px;">
        <h2 style="margin:0; font-size: 24px; color: white;">🧵 HACCAR TEKSTİL — Canlı Stok Kataloğu</h2>
        <p style="margin:6px 0 0 0; font-size: 14px; color: #dbeafe;">Depomuzdaki güncel hazır kumaş top sayısı ve metraj bilgilerini inceleyebilirsiniz.</p>
    </div>
    """, unsafe_allow_html=True)

    # Zorunlu Kayıtlı Müşteri + Telefon + Şifre Doğrulaması
    if not st.session_state.get("portal_giris_tamam"):
        c_sol, c_orta, c_sag = st.columns([0.5, 2, 0.5])
        with c_orta:
            with st.container(border=True):
                # ADIM 2: Cari doğrulandı, ilk kez şifre oluşturma ekranı
                if st.session_state.get("portal_sifre_olustur_bekliyor"):
                    bekleyen_cari = st.session_state.get("portal_bekleyen_cari", "")
                    bekleyen_tel = st.session_state.get("portal_bekleyen_tel", "")
                    bekleyen_yazilan_firma = st.session_state.get("portal_bekleyen_yazilan_firma", bekleyen_cari)

                    st.markdown(f"#### 🔑 Hoş Geldiniz, {bekleyen_cari}")
                    st.info("Dışarıdan yetkisiz girişleri önlemek için bu hesaba özel bir şifre belirleyin. Tek haneli basit bir şifre (örneğin `5` veya `1234`) belirlemeniz yeterlidir.")

                    yeni_p_sifre = st.text_input(
                        "Belirlemek İstediğiniz Şifre (En az 1 karakter) *",
                        type="password",
                        placeholder="Örn: 5 veya 1234",
                        key="portal_yeni_sifre_input"
                    )
                    bc1, bc2 = st.columns(2)
                    with bc1:
                        if st.button("✅ Şifreyi Kaydet ve Kataloğa Gir", type="primary", use_container_width=True, key="btn_portal_sifre_kaydet"):
                            s_temiz = str(yeni_p_sifre or "").strip()
                            if len(s_temiz) < 1:
                                st.error("Lütfen en az 1 haneli bir şifre girin.")
                            else:
                                with st.spinner("Şifreniz kaydediliyor..."):
                                    musteri_portal_sifre_kaydet(bekleyen_cari, s_temiz)
                                    katalog_giris_log_yaz(bekleyen_yazilan_firma, bekleyen_tel, f"✅ İlk Şifre Oluşturuldu & Giriş ({bekleyen_cari})")
                                st.session_state["portal_giris_tamam"] = True
                                st.session_state["portal_aktif_firma"] = bekleyen_cari
                                st.session_state["portal_aktif_tel"] = bekleyen_tel
                                st.session_state.pop("portal_sifre_olustur_bekliyor", None)
                                st.rerun()
                    with bc2:
                        if st.button("⬅️ Geri Dön", use_container_width=True, key="btn_portal_sifre_iptal"):
                            st.session_state.pop("portal_sifre_olustur_bekliyor", None)
                            st.rerun()
                    return

                # ADIM 1: Telefon + Şirket Adı + Şifre Giriş Ekranı
                st.markdown("#### 🔐 Kayıtlı Müşteri Girişi")
                st.caption("Kataloğa girmek için kayıtlı **Cep Telefonu Numaranız**, **Şirket İsminiz** ve **Şifreniz** gereklidir. İlk girişinizde şifre alanını boş bırakıp devam edebilirsiniz.")

                m_tel = st.text_input(
                    "Kayıtlı Cep Telefonu Numaranız *",
                    placeholder="05XX XXX XX XX",
                    key="portal_login_tel"
                )
                m_firma = st.text_input(
                    "Şirket / Firma İsminiz *",
                    placeholder="Örn: İpekyol Tekstil...",
                    key="portal_login_firma"
                )
                m_sifre = st.text_input(
                    "Şifreniz (İlk girişte boş bırakın)",
                    type="password",
                    placeholder="Daha önce oluşturduysanız şifrenizi girin...",
                    key="portal_login_sifre"
                )

                if st.button("📋 Doğrula ve Kataloğu Aç", type="primary", use_container_width=True, key="portal_login_btn"):
                    firma_temiz = str(m_firma or "").strip()
                    tel_temiz = str(m_tel or "").strip()
                    girilen_sifre = str(m_sifre or "").strip()

                    if len(firma_temiz) < 2:
                        st.error("Lütfen geçerli bir Şirket / Firma İsmi girin.")
                    else:
                        tel_gecerli, tel_hata = tr_gsm_gecerli_mi(tel_temiz)
                        if not tel_gecerli:
                            st.error(f"⚠️ {tel_hata}")
                        else:
                            with st.spinner("Telefon, şirket kaydı ve şifre kontrol ediliyor..."):
                                dogrulandi, eslesen_cari_adi, kayitli_sifre, sonuc_mesaji = akilli_cari_dogrula(df_m, firma_temiz, tel_temiz)

                                if not dogrulandi:
                                    katalog_giris_log_yaz(firma_temiz, tel_temiz, f"⛔ Reddedildi ({sonuc_mesaji[:45]})")
                                    st.error(f"🚫 **Giriş Engellendi:** {sonuc_mesaji}")
                                else:
                                    # Cari doğrulandı! Şifresi yoksa şifre oluşturma ekranına yönlendir
                                    if not kayitli_sifre:
                                        st.session_state["portal_sifre_olustur_bekliyor"] = True
                                        st.session_state["portal_bekleyen_cari"] = eslesen_cari_adi
                                        st.session_state["portal_bekleyen_tel"] = tel_temiz
                                        st.session_state["portal_bekleyen_yazilan_firma"] = firma_temiz
                                        st.rerun()
                                    elif girilen_sifre == kayitli_sifre:
                                        katalog_giris_log_yaz(firma_temiz, tel_temiz, f"✅ Onaylandı ({eslesen_cari_adi} - Şifreli Giriş)")
                                        st.session_state["portal_giris_tamam"] = True
                                        st.session_state["portal_aktif_firma"] = eslesen_cari_adi
                                        st.session_state["portal_aktif_tel"] = tel_temiz
                                        st.rerun()
                                    else:
                                        katalog_giris_log_yaz(firma_temiz, tel_temiz, f"⛔ Hatalı Şifre ({eslesen_cari_adi})")
                                        st.error("🚫 **Hatalı Şifre!** Bu firma için daha önce oluşturulmuş şifre uyuşmuyor.")
        return

    # Giriş yapan müşteri üst bilgi barı
    u1, u2, u3 = st.columns([3.2, 1.1, 1.1])
    with u1:
        st.caption(f"👤 Hoş geldiniz, **{st.session_state.get('portal_aktif_firma', '')}** ({st.session_state.get('portal_aktif_tel', '')}) `✓ Doğrulanmış Müşteri`")
    with u2:
        if st.button("🔑 Şifre Değiştir", key="portal_sifre_degistir_btn", use_container_width=True):
            aktif_c = st.session_state.get("portal_aktif_firma", "")
            aktif_t = st.session_state.get("portal_aktif_tel", "")
            st.session_state["portal_giris_tamam"] = False
            st.session_state["portal_sifre_olustur_bekliyor"] = True
            st.session_state["portal_bekleyen_cari"] = aktif_c
            st.session_state["portal_bekleyen_tel"] = aktif_t
            st.session_state["portal_bekleyen_yazilan_firma"] = aktif_c
            st.rerun()
    with u3:
        if st.button("🔄 Çıkış Yap", key="portal_cikis_btn", use_container_width=True):
            st.session_state["portal_giris_tamam"] = False
            st.session_state.pop("portal_sifre_olustur_bekliyor", None)
            st.rerun()

    # Depodaki hazır stokları kalite + renk bazında hesapla
    if not df_t.empty:
        dep_m = df_t[df_t["durum"].astype(str).str.strip() == "Depoda"].copy()
        dep_m["renk_no"] = dep_m["renk_no"].astype(str).str.strip()
        dep_m["metre_num"] = dep_m["metre"].apply(sayi_temizle)
        stok_grp = dep_m.groupby("renk_no", as_index=False).agg(hazir_top=("id", "count"), hazir_mt=("metre_num", "sum"))
    else:
        stok_grp = pd.DataFrame(columns=["renk_no", "hazir_top", "hazir_mt"])

    if df_k.empty:
        st.info("Katalog şu anda güncellenmektedir.")
        return

    df_k["renk_no"] = df_k["renk_no"].astype(str).str.strip()
    df_k["kalite_ad"] = df_k["kalite_ad"].fillna("Diğer Kumaşlar").astype(str).str.strip()
    df_k["renk_adi"] = df_k["renk_adi"].fillna("").astype(str).str.strip()
    df_k["gorsel_url"] = df_k["gorsel_url"].fillna("").astype(str).str.strip() if "gorsel_url" in df_k.columns else ""

    katalog_df = df_k.merge(stok_grp, on="renk_no", how="left")
    katalog_df["hazir_top"] = katalog_df["hazir_top"].fillna(0).astype(int)
    katalog_df["hazir_mt"] = katalog_df["hazir_mt"].fillna(0.0)

    fc1, fc2, fc3 = st.columns([2, 2, 1.3])
    with fc1:
        kaliteler = ["Tümü"] + sorted(katalog_df["kalite_ad"].unique().tolist())
        sec_kalite = st.selectbox("Kumaş Kalitesi Seçin", kaliteler, key="portal_kalite_sec")
    with fc2:
        renk_ara = st.text_input("Renk Adı veya Kodu Ara", placeholder="Örn: Ekru, Siyah, 5321...", key="portal_renk_ara")
    with fc3:
        sadece_stokta = st.checkbox("Sadece Stokta Olanlar", value=True, key="portal_sadece_stok")

    filtre_df = katalog_df.copy()
    if sec_kalite != "Tümü":
        filtre_df = filtre_df[filtre_df["kalite_ad"] == sec_kalite]
    if sadece_stokta:
        filtre_df = filtre_df[filtre_df["hazir_mt"] > 0]
    if renk_ara.strip():
        q = tr_kucuk(renk_ara.strip())
        filtre_df = filtre_df[
            filtre_df["renk_no"].apply(lambda x: q in tr_kucuk(x)) |
            filtre_df["renk_adi"].apply(lambda x: q in tr_kucuk(x)) |
            filtre_df["kalite_ad"].apply(lambda x: q in tr_kucuk(x))
        ]

    if filtre_df.empty:
        st.warning("Seçilen filtreye uygun kumaş/renk bulunamadı. 'Sadece Stokta Olanlar' kutucuğunu kaldırarak tüm kartelayı inceleyebilirsiniz.")
    else:
        for kalite_adi, grp in filtre_df.groupby("kalite_ad", sort=True):
            toplam_kalite_mt = float(grp["hazir_mt"].sum())
            toplam_kalite_top = int(grp["hazir_top"].sum())
            st.markdown(f"### 🧵 {kalite_adi}  —  `{toplam_kalite_top} Top  |  {toplam_kalite_mt:,.2f} mt Hazır`")

            kartlar = list(grp.sort_values(["hazir_mt", "renk_no"], ascending=[False, True]).iterrows())
            for i in range(0, len(kartlar), 3):
                cols = st.columns(3)
                for j in range(3):
                    if i + j >= len(kartlar):
                        break
                    _, row = kartlar[i + j]
                    r_no = row["renk_no"]
                    r_ad = row["renk_adi"]
                    h_mt = float(row["hazir_mt"])
                    h_top = int(row["hazir_top"])
                    g_url = row["gorsel_url"]

                    with cols[j]:
                        with st.container(border=True):
                            g_bytes = drive_gorsel_bytes_getir(g_url) if g_url else None
                            if g_bytes:
                                st.image(g_bytes, use_container_width=True)
                            else:
                                st.markdown(
                                    f"""<div style="height:140px; background:linear-gradient(135deg,#f1f5f9,#e2e8f0); border-radius:8px; display:flex; align-items:center; justify-content:center; color:#475569; font-weight:600; font-size:15px;">
                                    Kartela Kodu: {r_no}
                                    </div>""",
                                    unsafe_allow_html=True
                                )

                            baslik_txt = f"**{r_ad}** ({r_no})" if r_ad else f"**Renk No: {r_no}**"
                            st.markdown(baslik_txt)

                            if h_mt > 0:
                                st.success(f"✅ Hazır Stok: **{h_top} Top**  |  **{h_mt:.2f} mt**")
                            else:
                                st.warning("⏳ Üretim / Boyahane Sürecinde")
            st.markdown("---")

    st.info("📞 Sipariş, numune veya termin bilgisi için satış ekibimizle telefon veya WhatsApp üzerinden iletişime geçebilirsiniz.")

# URL'de ?musteri=1 varsa doğrudan Müşteri Kataloğu Portalını aç
if str(st.query_params.get("musteri", "")).strip().lower() in ("1", "true", "evet", "katalog"):
    musteri_katalog_portali_ciz()
    st.stop()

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

# --- 2. ÇOKLU KULLANICI & ADMİN GİRİŞ KONTROLÜ ---
def sifre_kontrol():
    if st.session_state.get("giris_yapildi") is True:
        return

    st.title("🔒 Haccar Tekstil | Kullanıcı Girişi")
    df_kul = kullanicilari_getir_cached()
    aktif_kul = df_kul[df_kul["durum"].astype(str).str.strip().str.lower() != "pasif"].copy()
    if aktif_kul.empty:
        varsayilan_sifre = str(st.secrets.get("APP_PASSWORD", "1234")).strip()
        aktif_kul = pd.DataFrame([{"kullanici_adi": "Emir", "sifre": varsayilan_sifre, "rol": "Admin", "durum": "Aktif"}])

    kullanici_listesi = aktif_kul["kullanici_adi"].astype(str).str.strip().tolist()
    c1, _ = st.columns([1, 2])
    with c1:
        secilen_kul = st.selectbox("Kullanıcı Seçin", kullanici_listesi, key="login_user_select")
        sifre = st.text_input("Erişim Şifresi", type="password", key="login_pass_input")
        if st.button("Giriş Yap", type="primary", use_container_width=True, key="btn_login_submit"):
            eslesen = aktif_kul[aktif_kul["kullanici_adi"].astype(str).str.strip() == secilen_kul]
            kayitli_sifre = str(eslesen.iloc[0]["sifre"]).strip() if not eslesen.empty else ""
            rol_bilgisi = str(eslesen.iloc[0]["rol"]).strip() if not eslesen.empty else "Personel"
            if sifre.strip() == kayitli_sifre or (rol_bilgisi.lower() == "admin" and sifre.strip() == str(st.secrets.get("APP_PASSWORD", "")).strip()):
                st.session_state["giris_yapildi"] = True
                st.session_state["aktif_kullanici"] = secilen_kul
                st.session_state["aktif_rol"] = rol_bilgisi if rol_bilgisi else "Personel"
                st.rerun()
            else:
                st.error("Hatalı şifre!")
    st.stop()

sifre_kontrol()

AKTIF_KULLANICI = st.session_state.get("aktif_kullanici", "Emir")
AKTIF_ROL = st.session_state.get("aktif_rol", "Admin")
ADMIN_MI = (AKTIF_ROL.strip().lower() == "admin")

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

def sonraki_fis_no_getir(df_sevkiyat):
    en_yuksek = 1000
    if not df_sevkiyat.empty and "fis_no" in df_sevkiyat.columns:
        for val in df_sevkiyat["fis_no"].dropna().astype(str):
            temiz = val.strip()
            if temiz.isdigit():
                num = int(temiz)
                if num > en_yuksek:
                    en_yuksek = num
    return str(en_yuksek + 1)

def mukerrer_fis_kontrol(df_toplar_mevcut, kontrol_edilecek_df, boyahane_adi="", boyahane_kodu=""):
    kayitli_barkod_bilgi = {}
    if not df_toplar_mevcut.empty and "barkod" in df_toplar_mevcut.columns:
        for _, r in df_toplar_mevcut.iterrows():
            b = barkod_temizle(r.get("barkod", ""))
            if b:
                kayitli_barkod_bilgi[b] = {
                    "id": metin_hucre_temizle(r.get("id", "")),
                    "durum": metin_hucre_temizle(r.get("durum", "Depoda")),
                    "ekleyen": metin_hucre_temizle(r.get("ekleyen", "")),
                    "metre": sayi_temizle(r.get("metre", 0)),
                }

    sistemde_var = []
    tablo_ici_tekrar = []
    gorulen_bu_tabloda = set()

    for _, r in kontrol_edilecek_df.iterrows():
        mt = sayi_temizle(r.get("metre", 0))
        if mt <= 0:
            continue
        b = barkod_temizle(r.get("barkod", ""))
        if not b:
            continue
        if b in gorulen_bu_tabloda and b not in tablo_ici_tekrar:
            tablo_ici_tekrar.append(b)
        gorulen_bu_tabloda.add(b)

        if b in kayitli_barkod_bilgi and not any(x["barkod"] == b for x in sistemde_var):
            bilgi = kayitli_barkod_bilgi[b]
            sistemde_var.append({
                "barkod": b,
                "id": bilgi["id"],
                "durum": bilgi["durum"],
                "ekleyen": bilgi["ekleyen"],
                "metre": bilgi["metre"],
            })

    barkodsuz_ayni_fis = False
    yeni_mt_listesi = sorted([
        round(sayi_temizle(r.get("metre", 0)), 2)
        for _, r in kontrol_edilecek_df.iterrows()
        if sayi_temizle(r.get("metre", 0)) > 0
    ])
    if len(yeni_mt_listesi) >= 2 and not sistemde_var and not df_toplar_mevcut.empty:
        b_hedef = tr_kucuk(boyahane_adi.strip())
        k_hedef = tr_kucuk(boyahane_kodu.strip())
        if b_hedef and k_hedef:
            ayni_parti = df_toplar_mevcut[
                (df_toplar_mevcut["boyahane"].apply(lambda x: tr_kucuk(str(x).strip())) == b_hedef) &
                (df_toplar_mevcut["boyahane_kodu"].apply(lambda x: tr_kucuk(str(x).strip())) == k_hedef)
            ]
            if len(ayni_parti) == len(yeni_mt_listesi):
                mevcut_mt_listesi = sorted([round(sayi_temizle(x), 2) for x in ayni_parti["metre"].tolist()])
                if mevcut_mt_listesi == yeni_mt_listesi:
                    barkodsuz_ayni_fis = True

    return sistemde_var, tablo_ici_tekrar, barkodsuz_ayni_fis

def telefon_whatsapp_formatla(tel):
    if not tel or pd.isna(tel):
        return ""
    rakamlar = re.sub(r"\D", "", str(tel))
    if not rakamlar:
        return ""
    if rakamlar.startswith("00"):
        rakamlar = rakamlar[2:]
    elif rakamlar.startswith("0") and len(rakamlar) == 11:
        rakamlar = "90" + rakamlar[1:]
    elif len(rakamlar) == 10 and rakamlar.startswith("5"):
        rakamlar = "90" + rakamlar
    return rakamlar

def musteri_telefon_bul(df_musteriler, firma_adi):
    if df_musteriler.empty or not firma_adi:
        return ""
    hedef = str(firma_adi).strip().lower()
    eslesen = df_musteriler[df_musteriler["firma_adi"].astype(str).str.strip().str.lower() == hedef]
    if not eslesen.empty and "telefon" in eslesen.columns:
        return str(eslesen.iloc[0]["telefon"]).strip()
    return ""

def musteri_tam_adres_bul(df_musteriler, firma_adi):
    if df_musteriler.empty or not firma_adi:
        return "", ""
    hedef = tr_kucuk(str(firma_adi).strip())
    eslesen = df_musteriler[df_musteriler["firma_adi"].apply(lambda x: tr_kucuk(str(x).strip())) == hedef]
    if eslesen.empty:
        return "", ""
    r = eslesen.iloc[0]
    adres = metin_hucre_temizle(r.get("adres", ""))
    ilce = metin_hucre_temizle(r.get("ilce", ""))
    il = metin_hucre_temizle(r.get("il", ""))
    tel = metin_hucre_temizle(r.get("telefon", ""))
    sehir_parca = " / ".join([p for p in [ilce, il] if p])
    tam_adres = f"{adres}\n{sehir_parca}".strip() if (adres and sehir_parca) else (adres or sehir_parca)
    return tam_adres, tel

def ocr_sayi_duzelt(val, max_makul=250.0):
    num = sayi_temizle(val)
    if num >= max_makul:
        num = round(num / 100.0, 2)
    return num

def yeni_musteri_sisteme_kaydet(df_musteriler, firma_adi, detay_dict):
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
        f"Ekleyen: {AKTIF_KULLANICI}",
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

# --- CANLI KAMERA İLE BARKOD OKUYUCU BİLEŞENİ ---
def kamera_barkod_tarayici_ciz():
    html_kod = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        html, body {
            margin: 0;
            padding: 0;
            width: 100%;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: transparent;
        }
        .kutu {
            border: 1px solid #d0d7de;
            border-radius: 10px;
            padding: 10px;
            background: #f8fafc;
        }
        .ust-bar {
            display: flex;
            gap: 8px;
            align-items: center;
        }
        button {
            flex: 1;
            height: 44px;
            border: none;
            border-radius: 8px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            color: white;
        }
        #btnBaslat { background-color: #0d6efd; }
        #btnDurdur { background-color: #dc3545; display: none; }
        #videoAlani {
            position: relative;
            width: 100%;
            margin-top: 8px;
            display: none;
            border-radius: 8px;
            overflow: hidden;
            background: #000;
        }
        video {
            width: 100%;
            max-height: 220px;
            object-fit: cover;
            display: block;
        }
        .nisangah {
            position: absolute;
            top: 50%;
            left: 10%;
            right: 10%;
            height: 2px;
            background: rgba(255, 59, 48, 0.85);
            box-shadow: 0 0 8px #ff3b30;
        }
        #durumMetni {
            margin-top: 6px;
            font-size: 13px;
            color: #334155;
            font-weight: 500;
        }
    </style>
    </head>
    <body>
    <div class="kutu">
        <div class="ust-bar">
            <button id="btnBaslat" type="button">📷 Kamera ile Barkod Okut</button>
            <button id="btnDurdur" type="button">⏹️ Kamerayı Kapat</button>
        </div>
        <div id="videoAlani">
            <video id="kameraVideo" playsinline muted></video>
            <div class="nisangah"></div>
        </div>
        <div id="durumMetni">Kamerayı açıp top etiketindeki barkoda tutun.</div>
    </div>
    <script>
    let stream = null;
    let taramaAktif = false;
    let sonOkunan = "";
    let sonOkumaZamani = 0;

    const btnBaslat = document.getElementById("btnBaslat");
    const btnDurdur = document.getElementById("btnDurdur");
    const videoAlani = document.getElementById("videoAlani");
    const video = document.getElementById("kameraVideo");
    const durumMetni = document.getElementById("durumMetni");

    function streamlitInputaYaz(kod) {
        const doc = window.parent.document;
        const input = doc.querySelector('input[aria-label="Okunan / Girilen Barkod No"]');
        if (!input) return;
        const setter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, "value").set;
        setter.call(input, kod);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        setTimeout(() => {
            input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
        }, 50);
    }

    function bipSesiCal() {
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.value = 1046;
            gain.gain.value = 0.15;
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.12);
        } catch (e) {}
    }

    function kamerayiDurdur() {
        taramaAktif = false;
        if (stream) {
            stream.getTracks().forEach(t => t.stop());
            stream = null;
        }
        videoAlani.style.display = "none";
        btnDurdur.style.display = "none";
        btnBaslat.style.display = "block";
        durumMetni.innerText = "Kamera kapatıldı.";
    }

    btnDurdur.addEventListener("click", kamerayiDurdur);

    btnBaslat.addEventListener("click", async () => {
        if (!("BarcodeDetector" in window)) {
            durumMetni.innerText = "⚠️ Bu tarayıcı canlı kamera barkod okumayı desteklemiyor. Chrome (Android) kullanın veya aşağıya barkodu yazın.";
            return;
        }
        try {
            stream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
                audio: false
            });
            video.srcObject = stream;
            await video.play();
            videoAlani.style.display = "block";
            btnBaslat.style.display = "none";
            btnDurdur.style.display = "block";
            durumMetni.innerText = "🔍 Barkod aranıyor... Kırmızı çizgiyi barkoda hizalayın.";
            taramaAktif = true;

            const detector = new window.BarcodeDetector({
                formats: ["code_128", "code_39", "ean_13", "ean_8", "qr_code", "itf", "codabar", "upc_a", "upc_e"]
            });

            const tara = async () => {
                if (!taramaAktif) return;
                try {
                    if (video.readyState === video.HAVE_ENOUGH_DATA) {
                        const barkodlar = await detector.detect(video);
                        if (barkodlar.length > 0) {
                            const raw = (barkodlar[0].rawValue || "").trim();
                            const simdi = Date.now();
                            if (raw && (raw !== sonOkunan || (simdi - sonOkumaZamani) > 2200)) {
                                sonOkunan = raw;
                                sonOkumaZamani = simdi;
                                if (navigator.vibrate) navigator.vibrate(120);
                                bipSesiCal();
                                durumMetni.innerText = "✅ Okundu: " + raw + " (Sepete aktarılıyor...)";
                                streamlitInputaYaz(raw);
                            }
                        }
                    }
                } catch (err) {}
                if (taramaAktif) requestAnimationFrame(tara);
            };
            requestAnimationFrame(tara);
        } catch (err) {
            durumMetni.innerText = "❌ Kamera açılamadı: " + err.message;
        }
    });
    </script>
    </body>
    </html>
    """
    components.html(html_kod, height=285)

# --- 3. PDF & STOK KARTELA GÖRSELİ OLUŞTURUCULAR ---
@st.cache_resource
def font_hazirla():
    font_yolu = "DejaVuSans.ttf"
    if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
        return font_yolu
    kaynaklar = [
        "https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans.ttf",
        "https://unpkg.com/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans.ttf",
        "https://raw.githubusercontent.com/matplotlib/matplotlib/main/lib/matplotlib/mpl-data/fonts/ttf/DejaVuSans.ttf",
    ]
    for url in kaynaklar:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp, open(font_yolu, "wb") as f:
                f.write(resp.read())
            if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
                return font_yolu
        except Exception:
            continue
    return None

@st.cache_resource
def font_bold_hazirla():
    font_yolu = "DejaVuSans-Bold.ttf"
    if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
        return font_yolu
    kaynaklar = [
        "https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans-Bold.ttf",
        "https://unpkg.com/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans-Bold.ttf",
        "https://raw.githubusercontent.com/matplotlib/matplotlib/main/lib/matplotlib/mpl-data/fonts/ttf/DejaVuSans-Bold.ttf",
    ]
    for url in kaynaklar:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp, open(font_yolu, "wb") as f:
                f.write(resp.read())
            if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
                return font_yolu
        except Exception:
            continue
    return font_hazirla()

def sabit_logo_yol_getir():
    uygulama_dizini = os.path.dirname(os.path.abspath(__file__))
    aranacak_dizinler = [uygulama_dizini, os.getcwd(), "."]
    aday_isimler = ["logo.jpg", "logo.png", "logo.jpeg", "LOGO.jpg", "LOGO.png", "LOGO.jpeg"]

    for dizin in aranacak_dizinler:
        if not os.path.isdir(dizin):
            continue
        mevcut_dosyalar = os.listdir(dizin)
        for aday in aday_isimler:
            if aday in mevcut_dosyalar:
                return os.path.join(dizin, aday)
        for f_name in mevcut_dosyalar:
            if f_name.lower().startswith("logo.") and f_name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                return os.path.join(dizin, f_name)
    return None

def sabit_logo_stream_getir():
    bulunan_yol = sabit_logo_yol_getir()
    if not bulunan_yol or not os.path.exists(bulunan_yol):
        return None
    try:
        img = Image.open(bulunan_yol)
        if img.mode in ("RGBA", "P", "LA"):
            arka_plan = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            arka_plan.paste(img, mask=img.split()[-1])
            img = arka_plan
        elif img.mode != "RGB":
            img = img.convert("RGB")

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        buf.seek(0)
        return buf
    except Exception:
        return None

def sigan_hucre_yaz(pdf, font_adi, genislik, yukseklik, metin, hiza="L", border=0, baz_boyut=6.8, min_boyut=3.2, stil="", fill=False):
    s = str(metin)
    boyut = baz_boyut
    pdf.set_font(font_adi, stil, boyut)
    hedef_genislik = genislik - 0.6
    while boyut > min_boyut and pdf.get_string_width(s) > hedef_genislik:
        boyut -= 0.25
        pdf.set_font(font_adi, stil, boyut)
    pdf.cell(genislik, yukseklik, s, border=border, align=hiza, fill=fill)

def pdf_zarf_olustur(ambar_adi, firma_adi, adres_metni, telefon_metni, top_sayisi, telefon_ekle=False):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    pdf = FPDF(orientation="L", unit="mm", format=(114, 162))
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_bold_path or font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    pdf.set_xy(9, 9)
    ambar_temiz = str(ambar_adi or "").strip()
    pdf.set_font(font_adi, "B", 11.5)
    pdf.multi_cell(72, 5.4, tr_temizle(ambar_temiz.upper()), align="L")

    pdf.set_xy(68, 35)
    pdf.set_font(font_adi, "B", 13.0)
    pdf.multi_cell(86, 6.0, tr_temizle(str(firma_adi or "").strip().upper()), align="L")

    detay_satirlari = []
    if str(adres_metni or "").strip():
        detay_satirlari.append(str(adres_metni).strip())
    if telefon_ekle and str(telefon_metni or "").strip():
        detay_satirlari.append(f"Tel: {str(telefon_metni).strip()}")

    if detay_satirlari:
        pdf.ln(1.0)
        pdf.set_x(68)
        pdf.set_font(font_adi, "", 8.8)
        pdf.multi_cell(86, 4.4, tr_temizle("\n".join(detay_satirlari)), align="L")

    kutu_w = 68
    kutu_x = (162 - kutu_w) / 2
    pdf.set_draw_color(60, 60, 60)
    pdf.set_line_width(0.4)
    pdf.set_xy(kutu_x, 94)
    pdf.set_font(font_adi, "B", 12)
    pdf.cell(kutu_w, 9.5, tr_temizle(f"TOPLAM: {int(top_sayisi)} TOP"), border=1, align="C")

    return bytes(pdf.output())

def zarf_yazdir_butonu_ciz(pdf_bytes, dosya_adi, etiket="✉️ Zarf Yazdır", key_suffix="zarf"):
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#0d6efd; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#0b5ed7; }}
    </style></head><body>
    <button id="zarfBtn_{key_suffix}">{etiket}</button>
    <script>
    document.getElementById('zarfBtn_{key_suffix}').addEventListener('click', () => {{
        const bc = atob('{b64_pdf}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const url = URL.createObjectURL(new Blob([new Uint8Array(bn)], {{ type: 'application/pdf' }}));
        const w = window.open(url, '_blank');
        if (!w) {{ const a = document.createElement('a'); a.href = url; a.target = '_blank'; a.download = {guvenli_dosya}; a.click(); }}
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)

def ceki_kayitlari_olustur(kalemler_df):
    calisma_df = kalemler_df.copy()
    calisma_df["_kalite"] = calisma_df["Kalite Adı"].astype(str).str.strip()
    calisma_df["_renk_no"] = calisma_df["Renk No"].astype(str).str.strip()
    calisma_df["_renk_adi"] = calisma_df["Renk Adı"].astype(str).str.strip() if "Renk Adı" in calisma_df.columns else ""
    calisma_df["_barkod"] = calisma_df["Barkod"].apply(barkod_temizle) if "Barkod" in calisma_df.columns else ""
    calisma_df["_mt"] = pd.to_numeric(calisma_df["Metre (mt)"], errors="coerce").fillna(0.0)
    calisma_df["_kg"] = pd.to_numeric(calisma_df["Kilo (kg)"], errors="coerce").fillna(0.0)

    kayitlar = []
    global_top_sayaci = 0

    for (kalite_grp, renk_no_grp, renk_adi_grp), grp in calisma_df.groupby(["_kalite", "_renk_no", "_renk_adi"], sort=False):
        renk_tam = f"{renk_no_grp} {renk_adi_grp}".strip() if renk_adi_grp else renk_no_grp
        grup_baslik = f"{kalite_grp} — {renk_tam}".strip(" —")
        kayitlar.append({
            "tip": "grup_baslik",
            "baslik": grup_baslik,
        })
        for _, row in grp.iterrows():
            global_top_sayaci += 1
            b_kod = row["_barkod"] if row["_barkod"] else "-"
            kayitlar.append({
                "tip": "top",
                "no": str(global_top_sayaci),
                "barkod": b_kod,
                "mt": f"{row['_mt']:.2f}",
                "kg": f"{row['_kg']:.2f}",
            })
        kayitlar.append({
            "tip": "ara_toplam",
            "etiket": f"{len(grp)} Top",
            "mt": f"{grp['_mt'].sum():.2f}",
            "kg": f"{grp['_kg'].sum():.2f}",
        })

    return kayitlar, global_top_sayaci

def pdf_olustur_a5(kalemler_df, fis_no, firma, tarih):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    pdf = FPDF(orientation="P", unit="mm", format="A5")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_bold_path or font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    def antet_ciz():
        logo_buf = sabit_logo_stream_getir()
        if logo_buf is not None:
            pdf.image(logo_buf, x=4, y=4, w=28)
        else:
            pdf.set_xy(4, 5.5)
            pdf.set_font(font_adi, "B", 10)
            pdf.cell(65, 5, tr_temizle("HACCAR TEKSTİL"), ln=False, align="L")

        pdf.set_xy(74, 4.5)
        pdf.set_font(font_adi, "B", 9.5)
        pdf.cell(70, 4.5, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")
        pdf.set_x(74)
        pdf.set_font(font_adi, "", 7.0)
        pdf.cell(70, 3.8, tr_temizle(f"Fiş No: {fis_no}  |  Tarih: {tarih}"), ln=True, align="R")

        pdf.set_draw_color(175, 175, 175)
        pdf.set_xy(4, 15.2)
        sigan_hucre_yaz(
            pdf, font_adi, 140, 6.2,
            tr_temizle(f"Müşteri / Firma: {str(firma).strip().upper()}"),
            hiza="L", border="B", baz_boyut=10.5, min_boyut=7.5, stil="B"
        )

    antet_ciz()

    blok_x_koordinatlari = [4.0, 51.25, 98.5]
    kolon_genislikleri = [5.5, 17.0, 12.0, 11.0]
    blok_toplam_w = sum(kolon_genislikleri)
    kolon_basliklari = ["No", "Barkod", "Mt", "Kg"]
    kolon_hizalari = ["C", "C", "R", "R"]
    satir_yuksekligi = 4.4
    baslik_yuksekligi = 4.8
    blok_satir_kapasitesi = 34

    def blok_basligi_ciz(x_pos, y_pos):
        pdf.set_xy(x_pos, y_pos)
        pdf.set_draw_color(110, 110, 110)
        pdf.set_font(font_adi, "B", 6.0)
        for i in range(4):
            pdf.cell(kolon_genislikleri[i], baslik_yuksekligi, tr_temizle(kolon_basliklari[i]), border="TB", align=kolon_hizalari[i])

    kayitlar, toplam_top = ceki_kayitlari_olustur(kalemler_df)
    toplam_satir_adedi = len(kayitlar)
    sayfa_basi_kapasite = blok_satir_kapasitesi * 3
    tablo_ust_y = 22.8
    son_y = tablo_ust_y + baslik_yuksekligi

    for sayfa_baslangic in range(0, max(toplam_satir_adedi, 1), sayfa_basi_kapasite):
        if sayfa_baslangic > 0:
            pdf.add_page()
            antet_ciz()

        sayfa_dilimi = kayitlar[sayfa_baslangic: sayfa_baslangic + sayfa_basi_kapasite]
        dilim_adedi = len(sayfa_dilimi)
        gereken_blok = max(1, min(3, (dilim_adedi + blok_satir_kapasitesi - 1) // blok_satir_kapasitesi))
        for b_idx in range(gereken_blok):
            blok_basligi_ciz(blok_x_koordinatlari[b_idx], tablo_ust_y)

        max_satir_bu_sayfada = 0
        for i, item in enumerate(sayfa_dilimi):
            blok_no = i // blok_satir_kapasitesi
            satir_no = i % blok_satir_kapasitesi
            max_satir_bu_sayfada = max(max_satir_bu_sayfada, satir_no + 1)

            x_cur = blok_x_koordinatlari[blok_no]
            y_cur = tablo_ust_y + baslik_yuksekligi + (satir_no * satir_yuksekligi)
            pdf.set_xy(x_cur, y_cur)

            if item["tip"] == "grup_baslik":
                pdf.set_fill_color(232, 236, 242)
                pdf.set_draw_color(130, 130, 130)
                sigan_hucre_yaz(pdf, font_adi, blok_toplam_w, satir_yuksekligi, tr_temizle(item["baslik"]), hiza="L", border="TB", baz_boyut=6.1, min_boyut=3.5, stil="B", fill=True)
            elif item["tip"] == "top":
                pdf.set_draw_color(232, 232, 232)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[0], satir_yuksekligi, tr_temizle(item["no"]), hiza="C", border="B", baz_boyut=5.9, min_boyut=3.4)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[1], satir_yuksekligi, tr_temizle(item["barkod"]), hiza="C", border="B", baz_boyut=5.7, min_boyut=3.0)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="B", baz_boyut=5.9, min_boyut=3.4)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="B", baz_boyut=5.9, min_boyut=3.4)
            else:
                pdf.set_fill_color(244, 245, 247)
                pdf.set_draw_color(145, 145, 145)
                etiket_w = kolon_genislikleri[0] + kolon_genislikleri[1]
                sigan_hucre_yaz(pdf, font_adi, etiket_w, satir_yuksekligi, tr_temizle(f"Ara Toplam ({item['etiket']})"), hiza="L", border="TB", baz_boyut=5.4, min_boyut=3.2, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="TB", baz_boyut=5.8, min_boyut=3.4, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="TB", baz_boyut=5.8, min_boyut=3.4, stil="B", fill=True)

        son_y = tablo_ust_y + baslik_yuksekligi + (max_satir_bu_sayfada * satir_yuksekligi) + 2.5

    grup = kalemler_df.groupby("Kalite Adı", as_index=False).agg(Top_Sayisi=("Metre (mt)", "count"), Toplam_Mt=("Metre (mt)", "sum"), Toplam_Kg=("Kilo (kg)", "sum"))
    if son_y + 11 + (len(grup) * 4.0) > 205:
        pdf.add_page()
        antet_ciz()
        son_y = 23.5

    pdf.set_draw_color(140, 140, 140)
    pdf.set_xy(4, son_y)
    pdf.set_font(font_adi, "B", 7.4)
    pdf.cell(140, 4.2, tr_temizle("Kumaş Toplamı"), ln=True)
    pdf.set_font(font_adi, "", 7.0)
    for _, g in grup.iterrows():
        pdf.set_x(4)
        pdf.cell(140, 3.9, tr_temizle(f"• {g['Kalite Adı']}:  {int(g['Top_Sayisi'])} Top  |  {g['Toplam_Mt']:.2f} mt  |  {g['Toplam_Kg']:.2f} kg"), ln=True)

    pdf.ln(0.8)
    pdf.set_x(4)
    pdf.set_font(font_adi, "B", 8.2)
    pdf.cell(140, 5.5, tr_temizle(f"GENEL TOPLAM:  {toplam_top} Top  |  {kalemler_df['Metre (mt)'].sum():.2f} mt  |  {kalemler_df['Kilo (kg)'].sum():.2f} kg"), border="T", ln=True, align="R")

    return bytes(pdf.output())

def pdf_olustur_a4(kalemler_df, fis_no, firma, tarih):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_bold_path or font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    def antet_ciz():
        logo_buf = sabit_logo_stream_getir()
        if logo_buf is not None:
            pdf.image(logo_buf, x=6, y=6, w=40)
        else:
            pdf.set_xy(6, 8)
            pdf.set_font(font_adi, "B", 12)
            pdf.cell(90, 6, tr_temizle("HACCAR TEKSTİL"), ln=False, align="L")

        pdf.set_xy(110, 6.5)
        pdf.set_font(font_adi, "B", 12)
        pdf.cell(94, 5.5, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")
        pdf.set_x(110)
        pdf.set_font(font_adi, "", 8.2)
        pdf.cell(94, 4.5, tr_temizle(f"Fiş No: {fis_no}   |   Tarih: {tarih}"), ln=True, align="R")

        pdf.set_draw_color(180, 180, 180)
        pdf.set_xy(6, 21.5)
        sigan_hucre_yaz(
            pdf, font_adi, 198, 7.2,
            tr_temizle(f"Müşteri / Firma: {str(firma).strip().upper()}"),
            hiza="L", border="B", baz_boyut=12.5, min_boyut=8.5, stil="B"
        )

    antet_ciz()

    blok_x_koordinatlari = [6.0, 56.2, 106.4, 156.6]
    kolon_genislikleri = [6.0, 18.4, 12.0, 11.0]
    blok_toplam_w = sum(kolon_genislikleri)
    kolon_basliklari = ["No", "Barkod", "Mt", "Kg"]
    kolon_hizalari = ["C", "C", "R", "R"]
    satir_yuksekligi = 5.0
    baslik_yuksekligi = 5.4
    blok_satir_kapasitesi = 43

    def blok_basligi_ciz(x_pos, y_pos):
        pdf.set_xy(x_pos, y_pos)
        pdf.set_draw_color(110, 110, 110)
        pdf.set_font(font_adi, "B", 6.6)
        for i in range(4):
            pdf.cell(kolon_genislikleri[i], baslik_yuksekligi, tr_temizle(kolon_basliklari[i]), border="TB", align=kolon_hizalari[i])

    kayitlar, toplam_top = ceki_kayitlari_olustur(kalemler_df)
    toplam_satir_adedi = len(kayitlar)
    sayfa_basi_kapasite = blok_satir_kapasitesi * 4
    tablo_ust_y = 30.5
    son_y = tablo_ust_y + baslik_yuksekligi

    for sayfa_baslangic in range(0, max(toplam_satir_adedi, 1), sayfa_basi_kapasite):
        if sayfa_baslangic > 0:
            pdf.add_page()
            antet_ciz()

        sayfa_dilimi = kayitlar[sayfa_baslangic: sayfa_baslangic + sayfa_basi_kapasite]
        dilim_adedi = len(sayfa_dilimi)
        gereken_blok = max(1, min(4, (dilim_adedi + blok_satir_kapasitesi - 1) // blok_satir_kapasitesi))
        for b_idx in range(gereken_blok):
            blok_basligi_ciz(blok_x_koordinatlari[b_idx], tablo_ust_y)

        max_satir_bu_sayfada = 0
        for i, item in enumerate(sayfa_dilimi):
            blok_no = i // blok_satir_kapasitesi
            satir_no = i % blok_satir_kapasitesi
            max_satir_bu_sayfada = max(max_satir_bu_sayfada, satir_no + 1)

            x_cur = blok_x_koordinatlari[blok_no]
            y_cur = tablo_ust_y + baslik_yuksekligi + (satir_no * satir_yuksekligi)
            pdf.set_xy(x_cur, y_cur)

            if item["tip"] == "grup_baslik":
                pdf.set_fill_color(232, 236, 242)
                pdf.set_draw_color(130, 130, 130)
                sigan_hucre_yaz(pdf, font_adi, blok_toplam_w, satir_yuksekligi, tr_temizle(item["baslik"]), hiza="L", border="TB", baz_boyut=6.7, min_boyut=3.8, stil="B", fill=True)
            elif item["tip"] == "top":
                pdf.set_draw_color(232, 232, 232)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[0], satir_yuksekligi, tr_temizle(item["no"]), hiza="C", border="B", baz_boyut=6.5, min_boyut=3.8)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[1], satir_yuksekligi, tr_temizle(item["barkod"]), hiza="C", border="B", baz_boyut=6.2, min_boyut=3.2)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="B", baz_boyut=6.5, min_boyut=3.8)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="B", baz_boyut=6.5, min_boyut=3.8)
            else:
                pdf.set_fill_color(244, 245, 247)
                pdf.set_draw_color(145, 145, 145)
                etiket_w = kolon_genislikleri[0] + kolon_genislikleri[1]
                sigan_hucre_yaz(pdf, font_adi, etiket_w, satir_yuksekligi, tr_temizle(f"Ara Toplam ({item['etiket']})"), hiza="L", border="TB", baz_boyut=6.0, min_boyut=3.5, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="TB", baz_boyut=6.4, min_boyut=3.8, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="TB", baz_boyut=6.4, min_boyut=3.8, stil="B", fill=True)

        son_y = tablo_ust_y + baslik_yuksekligi + (max_satir_bu_sayfada * satir_yuksekligi) + 4

    grup = kalemler_df.groupby("Kalite Adı", as_index=False).agg(Top_Sayisi=("Metre (mt)", "count"), Toplam_Mt=("Metre (mt)", "sum"), Toplam_Kg=("Kilo (kg)", "sum"))
    if son_y + 15 + (len(grup) * 5.0) > 290:
        pdf.add_page()
        antet_ciz()
        son_y = 31

    pdf.set_draw_color(140, 140, 140)
    pdf.set_xy(6, son_y)
    pdf.set_font(font_adi, "B", 8.5)
    pdf.cell(198, 5.5, tr_temizle("Kumaş Toplamı"), ln=True)
    pdf.set_font(font_adi, "", 8.0)
    for _, g in grup.iterrows():
        pdf.set_x(6)
        pdf.cell(198, 4.8, tr_temizle(f"• {g['Kalite Adı']}:  {int(g['Top_Sayisi'])} Top  |  {g['Toplam_Mt']:.2f} mt  |  {g['Toplam_Kg']:.2f} kg"), ln=True)

    pdf.ln(1.2)
    pdf.set_x(6)
    pdf.set_font(font_adi, "B", 9.5)
    pdf.cell(198, 6.8, tr_temizle(f"GENEL TOPLAM:  {toplam_top} Top  |  {kalemler_df['Metre (mt)'].sum():.2f} mt  |  {kalemler_df['Kilo (kg)'].sum():.2f} kg"), border="T", ln=True, align="R")

    return bytes(pdf.output())

def pdf_olustur(kalemler_df, fis_no, firma, tarih, format_tipi="A5"):
    if format_tipi == "A4":
        return pdf_olustur_a4(kalemler_df, fis_no, firma, tarih)
    return pdf_olustur_a5(kalemler_df, fis_no, firma, tarih)

def stok_katalog_gorseli_olustur(hazir_stok_df):
    font_reg_path = font_hazirla()
    font_bold_path = font_bold_hazirla()

    def yukle_font(yol, boyut):
        try:
            if yol and os.path.exists(yol):
                return ImageFont.truetype(yol, boyut)
        except Exception:
            pass
        return ImageFont.load_default()

    f_baslik = yukle_font(font_bold_path, 34)
    f_alt = yukle_font(font_reg_path, 21)
    f_grup = yukle_font(font_bold_path, 26)
    f_satir_bold = yukle_font(font_bold_path, 23)
    f_satir = yukle_font(font_reg_path, 22)
    f_ozet = yukle_font(font_bold_path, 24)

    genislik = 1080
    kenar_bosluk = 48
    ust_alan_h = 155
    alt_alan_h = 110

    gruplar = list(hazir_stok_df.groupby("kalite_ad", sort=True))
    toplam_satir = sum(len(g) for _, g in gruplar)
    toplam_grup = len(gruplar)

    yukseklik = max(480, ust_alan_h + (toplam_grup * 68) + (toplam_satir * 54) + alt_alan_h + 40)
    img = Image.new("RGB", (genislik, yukseklik), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    draw.rectangle([(0, 0), (genislik, 130)], fill=(18, 38, 68))

    logo_yol = sabit_logo_yol_getir()
    metin_x = kenar_bosluk
    if logo_yol and os.path.exists(logo_yol):
        try:
            logo_img = Image.open(logo_yol).convert("RGB")
            oran = 78 / float(logo_img.height)
            yeni_w = int(logo_img.width * oran)
            logo_img = logo_img.resize((yeni_w, 78), Image.Resampling.LANCZOS)
            img.paste(logo_img, (kenar_bosluk, 26))
            metin_x = kenar_bosluk + yeni_w + 24
        except Exception:
            pass

    tarih_bugun = datetime.now().strftime("%d.%m.%Y")
    draw.text((metin_x, 28), "HACCAR TEKSTİL — HAZIR STOK LİSTESİ", fill=(255, 255, 255), font=f_baslik)
    draw.text((metin_x, 76), f"Güncel Depo Durumu  |  Tarih: {tarih_bugun}", fill=(203, 213, 225), font=f_alt)

    y = ust_alan_h
    genel_top = 0
    genel_mt = 0.0

    for kalite_adi, grp in gruplar:
        kalite_mt = float(grp["Metre"].sum())
        kalite_top = int(grp["Top"].sum())
        genel_top += kalite_top
        genel_mt += kalite_mt

        draw.rounded_rectangle([(kenar_bosluk, y), (genislik - kenar_bosluk, y + 52)], radius=10, fill=(29, 78, 216))
        draw.text((kenar_bosluk + 20, y + 11), str(kalite_adi).upper(), fill=(255, 255, 255), font=f_grup)
        grup_ozet_txt = f"{kalite_mt:,.2f} mt  ({kalite_top} Top)".replace(",", "X").replace(".", ",").replace("X", ".")
        bbox_g = draw.textbbox((0, 0), grup_ozet_txt, font=f_satir_bold)
        gw = bbox_g[2] - bbox_g[0]
        draw.text((genislik - kenar_bosluk - 20 - gw, y + 13), grup_ozet_txt, fill=(219, 234, 254), font=f_satir_bold)
        y += 60

        for idx, (_, row) in enumerate(grp.iterrows()):
            bg_renk = (255, 255, 255) if idx % 2 == 0 else (241, 245, 249)
            draw.rectangle([(kenar_bosluk, y), (genislik - kenar_bosluk, y + 48)], fill=bg_renk, outline=(226, 232, 240))

            r_no = str(row["renk_no"]).strip()
            r_ad = str(row["renk_adi"]).strip()
            renk_etiket = f"{r_ad}  ({r_no})" if r_ad else f"Renk No: {r_no}"
            draw.text((kenar_bosluk + 22, y + 11), f"•  {renk_etiket}", fill=(15, 23, 42), font=f_satir)

            mt_val = float(row["Metre"])
            top_val = int(row["Top"])
            sag_metin = f"{mt_val:,.2f} mt".replace(",", "X").replace(".", ",").replace("X", ".") + f"  ({top_val} Top)"
            bbox_r = draw.textbbox((0, 0), sag_metin, font=f_satir_bold)
            rw = bbox_r[2] - bbox_r[0]
            draw.text((genislik - kenar_bosluk - 22 - rw, y + 11), sag_metin, fill=(15, 118, 110), font=f_satir_bold)
            y += 50

        y += 14

    draw.rounded_rectangle([(kenar_bosluk, y + 6), (genislik - kenar_bosluk, y + 72)], radius=12, fill=(15, 23, 42))
    genel_mt_str = f"{genel_mt:,.2f} mt".replace(",", "X").replace(".", ",").replace("X", ".")
    alt_metin = f"TOPLAM HAZIR STOK:   {genel_top} Top   |   {genel_mt_str}"
    draw.text((kenar_bosluk + 24, y + 23), alt_metin, fill=(255, 255, 255), font=f_ozet)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()

def whatsapp_gorsel_gonder_butonu_ciz(png_bytes, dosya_adi, buton_etiketi="📲 WhatsApp'tan Görsel Gönder", key_suffix="wa_img"):
    b64_img = base64.b64encode(png_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#25D366; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#20bd5a; }}
    </style></head><body>
    <button id="waImgBtn_{key_suffix}">{buton_etiketi}</button>
    <script>
    document.getElementById('waImgBtn_{key_suffix}').addEventListener('click', async () => {{
        const bc = atob('{b64_img}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const file = new File([new Uint8Array(bn)], {guvenli_dosya}, {{ type: 'image/png' }});
        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{ await navigator.share({{ title: 'Haccar Tekstil Hazır Stok Listesi', files: [file] }}); return; }}
            catch (err) {{ if (err.name === 'AbortError') return; }}
        }}
        const a = document.createElement('a'); a.href = URL.createObjectURL(file); a.download = {guvenli_dosya};
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
        window.open('https://web.whatsapp.com/', '_blank');
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)

def musteri_katalog_link_paylas_ciz():
    html_kod = """
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body { margin:0; padding:0; width:100%; font-family:-apple-system,sans-serif; background:transparent; }
        .row { display:flex; gap:8px; align-items:center; }
        input { flex:1; height:42px; border:1px solid #cbd5e1; border-radius:8px; padding:0 12px; font-size:13px; background:#f8fafc; color:#0f172a; }
        button { height:42px; padding:0 14px; border:none; border-radius:8px; font-size:13px; font-weight:600; cursor:pointer; color:#fff; white-space:nowrap; }
        #btnCopy { background:#0d6efd; }
        #btnWa { background:#25D366; }
        #msg { font-size:12px; color:#15803d; margin-top:4px; font-weight:600; }
    </style></head><body>
    <div class="row">
        <input id="linkBox" type="text" readonly />
        <button id="btnCopy" type="button">📋 Linki Kopyala</button>
        <button id="btnWa" type="button">📲 WhatsApp'tan At</button>
    </div>
    <div id="msg"></div>
    <script>
        const baseUrl = window.parent.location.origin + window.parent.location.pathname;
        const portalUrl = baseUrl + "?musteri=1";
        const box = document.getElementById("linkBox");
        const msg = document.getElementById("msg");
        box.value = portalUrl;

        document.getElementById("btnCopy").addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(portalUrl);
                msg.innerText = "✅ Müşteri kataloğu linki kopyalandı!";
            } catch (e) {
                box.select();
                document.execCommand("copy");
                msg.innerText = "✅ Link kopyalandı!";
            }
        });

        document.getElementById("btnWa").addEventListener("click", () => {
            const metin = encodeURIComponent("Merhaba, Haccar Tekstil güncel hazır stok kataloğumuzu incelemek için linke tıklayabilirsiniz:\\n" + portalUrl);
            window.open("https://wa.me/?text=" + metin, "_blank");
        });
    </script>
    </body></html>
    """
    components.html(html_kod, height=68)

def pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi, key_suffix="prev"):
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#fff; color:#31333F; border:1px solid rgba(49,51,63,0.2); border-radius:8px; font-size:14px; cursor:pointer; white-space:nowrap; }}
        button:hover {{ border-color:#ff4b4b; color:#ff4b4b; }}
    </style></head><body>
    <button id="prevBtn_{key_suffix}">👁️ Ön İzleme</button>
    <script>
    document.getElementById('prevBtn_{key_suffix}').addEventListener('click', () => {{
        const bc = atob('{b64_pdf}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const url = URL.createObjectURL(new Blob([new Uint8Array(bn)], {{ type: 'application/pdf' }}));
        const w = window.open(url, '_blank');
        if (!w) {{ const a = document.createElement('a'); a.href = url; a.target = '_blank'; a.download = {guvenli_dosya}; a.click(); }}
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)

def whatsapp_pdf_gonder_butonu_ciz(pdf_bytes, dosya_adi, firma_adi, telefon_raw, buton_etiketi="📲 WhatsApp", key_suffix="wa"):
    wa_numara = telefon_whatsapp_formatla(telefon_raw)
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    guvenli_baslik = json.dumps(f"Çeki Listesi - {firma_adi}")
    wa_chat_url = f"https://wa.me/{wa_numara}" if wa_numara else "https://web.whatsapp.com/"

    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#25D366; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#20bd5a; }}
    </style></head><body>
    <button id="waBtn_{key_suffix}">{buton_etiketi}</button>
    <script>
    document.getElementById('waBtn_{key_suffix}').addEventListener('click', async () => {{
        const bc = atob('{b64_pdf}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const file = new File([new Uint8Array(bn)], {guvenli_dosya}, {{ type: 'application/pdf' }});
        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{ await navigator.share({{ title: {guvenli_baslik}, files: [file] }}); return; }}
            catch (err) {{ if (err.name === 'AbortError') return; }}
        }}
        const a = document.createElement('a'); a.href = URL.createObjectURL(file); a.download = {guvenli_dosya};
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
        window.open('{wa_chat_url}', '_blank');
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)

def ceki_listesi_iptal_ve_stoga_iade(hedef_fis_no):
    tum_svk = ws_sevkiyat.get_all_values()
    if len(tum_svk) <= 1:
        return 0
    svk_baslik = tum_svk[0]
    fis_idx = svk_baslik.index("fis_no") if "fis_no" in svk_baslik else 1
    renk_idx = svk_baslik.index("renk_no") if "renk_no" in svk_baslik else 4
    mt_idx = svk_baslik.index("metre") if "metre" in svk_baslik else 5
    kg_idx = svk_baslik.index("kg") if "kg" in svk_baslik else 6
    top_id_idx = svk_baslik.index("top_id") if "top_id" in svk_baslik else -1

    silinecek, kalan = [], [svk_baslik]
    for row in tum_svk[1:]:
        if len(row) > fis_idx and str(row[fis_idx]).strip() == str(hedef_fis_no).strip():
            silinecek.append(row)
        else:
            kalan.append(row)
    if not silinecek:
        return 0

    tum_toplar = ws_toplar.get_all_values()
    iade_say = 0
    if len(tum_toplar) > 1:
        top_baslik = tum_toplar[0]
        for k in TOPLAR_KOLONLARI:
            if k not in top_baslik:
                top_baslik.append(k)
        top_satirlar = [r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)] for r in tum_toplar[1:]]
        for svk_r in silinecek:
            tid = str(svk_r[top_id_idx]).strip() if (top_id_idx != -1 and len(svk_r) > top_id_idx) else ""
            s_renk = str(svk_r[renk_idx]).strip() if len(svk_r) > renk_idx else ""
            s_mt = sayi_temizle(svk_r[mt_idx]) if len(svk_r) > mt_idx else 0.0
            s_kg = sayi_temizle(svk_r[kg_idx]) if len(svk_r) > kg_idx else 0.0
            eslesti = False
            if tid:
                for t_r in top_satirlar:
                    if str(t_r[0]).strip() == tid:
                        if str(t_r[6]).strip() == "Depoda":
                            t_r[4] = tr_sayi_yaz(sayi_temizle(t_r[4]) + s_mt)
                            t_r[5] = tr_sayi_yaz(sayi_temizle(t_r[5]) + s_kg)
                        else:
                            t_r[6] = "Depoda"
                        eslesti = True
                        iade_say += 1
                        break
            if not eslesti:
                for t_r in top_satirlar:
                    if str(t_r[6]).strip() == "Sevk Edildi" and str(t_r[1]).strip() == s_renk and abs(sayi_temizle(t_r[4]) - s_mt) < 0.02:
                        t_r[6] = "Depoda"
                        eslesti = True
                        iade_say += 1
                        break
            if not eslesti and s_mt > 0:
                idler = [int(r[0]) for r in top_satirlar if str(r[0]).strip().isdigit()]
                y_id = (max(idler) + 1) if idler else 1
                yeni_s = [str(y_id), s_renk, "İade / İptal", "-", tr_sayi_yaz(s_mt), tr_sayi_yaz(s_kg), "Depoda", "", AKTIF_KULLANICI, simdi_damga(), "", ""]
                yeni_s = yeni_s[:len(top_baslik)] + [""] * max(0, len(top_baslik) - len(yeni_s))
                top_satirlar.append(yeni_s)
                iade_say += 1
        ws_toplar.clear()
        ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")

    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", kalan, value_input_option="USER_ENTERED")
    return iade_say

def ceki_listesi_guncelle(eski_fis_no, yeni_fis_no, yeni_firma, yeni_tarih, guncel_satirlar_df, eklenecek_yeni_top_idler):
    sevkiyat_baslik_kontrol()
    tum_svk = ws_sevkiyat.get_all_values()
    svk_baslik = tum_svk[0] if tum_svk else SEVKIYAT_KOLONLARI.copy()
    for k in SEVKIYAT_KOLONLARI:
        if k not in svk_baslik:
            svk_baslik.append(k)

    fis_idx = svk_baslik.index("fis_no")
    renk_idx = svk_baslik.index("renk_no")
    mt_idx = svk_baslik.index("metre")
    kg_idx = svk_baslik.index("kg")
    top_id_idx = svk_baslik.index("top_id")
    sevk_eden_idx = svk_baslik.index("sevk_eden")

    eski_svk, diger_svk, max_svk_id = {}, [], 0

    for r in tum_svk[1:]:
        r_tam = r + [""] * (len(svk_baslik) - len(r))
        if str(r_tam[0]).strip().isdigit():
            max_svk_id = max(max_svk_id, int(str(r_tam[0]).strip()))
        if str(r_tam[fis_idx]).strip() == str(eski_fis_no).strip():
            eski_svk[str(r_tam[0]).strip()] = r_tam
        else:
            diger_svk.append(r_tam)

    tum_toplar = ws_toplar.get_all_values()
    top_baslik = tum_toplar[0]
    top_satirlar = [r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)] for r in tum_toplar[1:]]

    korunan, yeni_bu_fis = set(), []
    guncel_zaman = simdi_damga()
    for _, row in guncel_satirlar_df.iterrows():
        sid = str(row["svk_id"]).strip()
        r_val = str(row["Renk No"]).strip()
        m_val = sayi_temizle(row["Metre (mt)"])
        k_val = sayi_temizle(row["Kilo (kg)"])
        tid = str(row.get("top_id", "")).strip()
        if m_val <= 0:
            continue
        korunan.add(sid)
        onceki_sevk_eden = eski_svk[sid][sevk_eden_idx] if sid in eski_svk and eski_svk[sid][sevk_eden_idx] else AKTIF_KULLANICI
        if AKTIF_KULLANICI not in onceki_sevk_eden:
            onceki_sevk_eden = f"{onceki_sevk_eden} (Düz: {AKTIF_KULLANICI})"
        yeni_bu_fis.append([sid, yeni_fis_no.strip(), yeni_tarih.strip(), yeni_firma.strip(), r_val, tr_sayi_yaz(m_val), tr_sayi_yaz(k_val), tid, onceki_sevk_eden, guncel_zaman])
        if tid:
            for t_r in top_satirlar:
                if str(t_r[0]).strip() == tid and str(t_r[6]).strip() == "Sevk Edildi":
                    t_r[1], t_r[4], t_r[5] = r_val, tr_sayi_yaz(m_val), tr_sayi_yaz(k_val)
                    break

    iade_say = 0
    for eid, er in eski_svk.items():
        if eid not in korunan:
            tid, sr, sm, sk = str(er[top_id_idx]).strip(), str(er[renk_idx]).strip(), sayi_temizle(er[mt_idx]), sayi_temizle(er[kg_idx])
            eslesti = False
            if tid:
                for t_r in top_satirlar:
                    if str(t_r[0]).strip() == tid:
                        if str(t_r[6]).strip() == "Depoda":
                            t_r[4], t_r[5] = tr_sayi_yaz(sayi_temizle(t_r[4]) + sm), tr_sayi_yaz(sayi_temizle(t_r[5]) + sk)
                        else:
                            t_r[6] = "Depoda"
                        eslesti, iade_say = True, iade_say + 1
                        break
            if not eslesti:
                for t_r in top_satirlar:
                    if str(t_r[6]).strip() == "Sevk Edildi" and str(t_r[1]).strip() == sr and abs(sayi_temizle(t_r[4]) - sm) < 0.02:
                        t_r[6], iade_say = "Depoda", iade_say + 1
                        break

    eklenen_say = 0
    if eklenecek_yeni_top_idler:
        h_set = {str(x).strip() for x in eklenecek_yeni_top_idler}
        for t_r in top_satirlar:
            tid_s = str(t_r[0]).strip()
            if tid_s in h_set and str(t_r[6]).strip() == "Depoda":
                t_r[6] = "Sevk Edildi"
                max_svk_id += 1
                eklenen_say += 1
                yeni_bu_fis.append([str(max_svk_id), yeni_fis_no.strip(), yeni_tarih.strip(), yeni_firma.strip(), str(t_r[1]).strip(), tr_sayi_yaz(sayi_temizle(t_r[4])), tr_sayi_yaz(sayi_temizle(t_r[5])), tid_s, AKTIF_KULLANICI, guncel_zaman])

    ws_toplar.clear()
    ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")
    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", [svk_baslik] + diger_svk + yeni_bu_fis, value_input_option="USER_ENTERED")
    return iade_say, eklenen_say

def musteri_excel_ayristir(yuklenen_df):
    if yuklenen_df.empty:
        return []
    basliklar = {"müşteri ve tedarikçi ismi", "müşteri adı", "firma adı", "ünvan", "unvan"}
    kayitlar = []
    for idx, row in yuklenen_df.iterrows():
        firma = metin_hucre_temizle(row.iloc[0]) if len(row) > 0 else ""
        if not firma or (idx == 0 and tr_kucuk(firma) in basliklar):
            continue
        kayitlar.append({
            "firma_adi": firma,
            "telefon": metin_hucre_temizle(row.iloc[5]) if len(row) > 5 else "",
            "eposta": metin_hucre_temizle(row.iloc[1]) if len(row) > 1 else "",
            "adres": metin_hucre_temizle(row.iloc[2]) if len(row) > 2 else "",
            "il": metin_hucre_temizle(row.iloc[3]) if len(row) > 3 else "",
            "ilce": metin_hucre_temizle(row.iloc[4]) if len(row) > 4 else "",
            "vergi_dairesi": metin_hucre_temizle(row.iloc[7]) if len(row) > 7 else "",
            "vergi_no": metin_hucre_temizle(row.iloc[8]) if len(row) > 8 else "",
            "not": "",
            "portal_sifre": ""
        })
    return kayitlar

# --- 4. GEMINI AI İLE FOTOĞRAFTAN FİŞ OKUMA ---
def fisi_yapay_zeka_ile_oku(image_bytes):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)
    img.thumbnail((1600, 1600))
    if img.mode in ("RGBA", "P", "LA"):
        arka_plan = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        arka_plan.paste(img, mask=img.split()[-1])
        img = arka_plan
    elif img.mode != "RGB":
        img = img.convert("RGB")

    temiz_buf = io.BytesIO()
    img.save(temiz_buf, format="JPEG", quality=90)
    temiz_buf.seek(0)
    temiz_img = Image.open(temiz_buf)

    prompt = """
    Bu bir boyahane / fason kumaş çeki listesi fotoğrafıdır. Fotoğraf yan veya ters çekilmiş olabilir, önce metni doğru yöne çevirerek dikkatlice oku.
    Sadece aşağıdaki JSON formatında yanıt ver, başka açıklama yazma:
    {
      "boyahane": "Fişi kesen boyahane veya fason firma adı (NOT: 'HACCAR TEKSTİL' malın sahibi/müşteridir, onu boyahane olarak YAZMA! Eğer fişte 'Acarer' geçiyorsa VEYA kumaş/renk bilgisi 'Abraham Saten' / 'Petrol' gibi Acarer Boyahanesi çeki listesi şablonundaysa mutlaka 'Acarer Boyahanesi' yaz. Başlıkta başka boyahane adı okunmuyorsa 'Fason Boyahane' yaz)",
      "kumas_cinsi": "Fişte yazan kumaş cinsi / kalitesi",
      "boyahane_renk_kodu": "Fişte yazan renk-varyant adı ve kodu",
      "toplar": [
        {"barkod": "Topun barkod veya seri numarası (yoksa boş string '')", "metre": 68.10, "kg": 20.80}
      ]
    }
    ÇOK ÖNEMLİ KURALLAR:
    - Fişteki her top satırının varsa 'Barkod No / Seri No / Top No' değerini 'barkod' alanına eksiksiz yaz (yoksa "" yaz). Sıra numarası (1, 2, 3...) ile barkod numarasını karıştırma!
    - Fişteki her top satırının 'Metre' ve 'NET Kg' (veya Kg) değerini ondalıklı sayı olarak oku (örneğin 68,10 -> 68.10, 20,80 -> 20.80).
    - ASLA virgülü/noktayı silip 6810 veya 2080 yapma!
    - En alttaki 'Toplam' satırını listeye EKLEME, sadece tek tek topları ekle.
    - Fişte kilo sütunu yoksa kg değerini 0.0 yaz.
    """

    aday_modeller = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash-lite"]
    son_hata = None

    for model_adi in aday_modeller:
        for deneme in range(2):
            try:
                resp = client.models.generate_content(
                    model=model_adi,
                    contents=[temiz_img, prompt],
                    config=types.GenerateContentConfig(response_mime_type="application/json")
                )
                ham_metin = (resp.text or "").strip()
                if ham_metin.startswith("```"):
                    ham_metin = re.sub(r"^```[a-zA-Z]*\n?", "", ham_metin)
                    ham_metin = re.sub(r"\n?```$", "", ham_metin).strip()
                veri = json.loads(ham_metin)

                if any(k in tr_kucuk(veri.get("kumas_cinsi", "") + veri.get("boyahane_renk_kodu", "") + veri.get("boyahane", "")) for k in ["abraham", "petrol", "acarer"]):
                    veri["boyahane"] = "Acarer Boyahanesi"

                for t in veri.get("toplar", []):
                    t["barkod"] = barkod_temizle(t.get("barkod", ""))
                    t["metre"] = ocr_sayi_duzelt(t.get("metre", 0), max_makul=250.0)
                    t["kg"] = ocr_sayi_duzelt(t.get("kg", 0), max_makul=120.0)
                return veri
            except Exception as e:
                son_hata = e
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    break
                time.sleep(1.2 * (deneme + 1))

    raise RuntimeError(f"Fiş okunamadı: {son_hata}")

# --- 5. VERİLERİ ÇEK ---
veriler = tum_verileri_yukle()
df_kartela = veriler["kartela"].copy()
df_eslestirme = veriler["eslestirme"].copy()
df_toplar = veriler["toplar"].copy()
df_sevkiyat = veriler["sevkiyat"].copy()
df_musteriler = veriler["musteriler"].copy()
df_kullanicilar = veriler["kullanicilar"].copy()
df_katalog_giris = veriler["katalog_giris"].copy()

SEKMELER = [
    "📸 Boyahane Fişi Yükle",
    "📦 Stok Yönetimi",
    "🚚 Sevkiyat Yap",
    "📄 Çeki Listesi",
    "🔗 Renk Eşleştirme",
    "📊 Özet, Kartela & Müşteriler"
]

if "aktif_sekme" not in st.session_state:
    st.session_state["aktif_sekme"] = SEKMELER[0]

def sekme_degisti_otomatik_kapat():
    st.session_state["sidebar_kapat_tetik"] = st.session_state.get("sidebar_kapat_tetik", 0) + 1
    st.session_state.pop("son_sevkiyat_wa", None)

with st.sidebar:
    st.markdown("### 🧵 HACCAR TEKSTİL")
    rol_rozeti = "👑 Admin" if ADMIN_MI else "👤 Personel"
    st.caption(f"**{AKTIF_KULLANICI}** ({rol_rozeti})")
    st.markdown("---")
    aktif_sekme = st.radio("Sayfalar", SEKMELER, label_visibility="collapsed", key="aktif_sekme", on_change=sekme_degisti_otomatik_kapat)
    st.markdown("---")
    if not df_toplar.empty:
        dep_sayac = df_toplar[df_toplar["durum"] == "Depoda"]
        dep_mt_ozet = float(dep_sayac["metre"].apply(sayi_temizle).sum()) if not dep_sayac.empty else 0.0
        st.caption(f"📦 **Depoda:** {len(dep_sayac)} Top  |  {dep_mt_ozet:,.2f} mt")
    if not df_katalog_giris.empty:
        onayli_sayisi = sum(1 for x in df_katalog_giris["kayitli_cari_durumu"].astype(str) if x.startswith("✅"))
        st.caption(f"👁️ **Katalog Girişi:** {onayli_sayisi} onaylı / {len(df_katalog_giris)} toplam")
    st.markdown("")
    if st.button("🚪 Çıkış Yap", use_container_width=True, key="btn_cikis_yap"):
        st.session_state["giris_yapildi"] = False
        st.session_state.pop("aktif_kullanici", None)
        st.session_state.pop("aktif_rol", None)
        st.session_state.pop("son_sevkiyat_wa", None)
        st.rerun()

if st.session_state.get("sidebar_kapat_tetik", 0) > 0:
    st.session_state["sidebar_kapat_tetik"] = 0
    benzersiz_id = str(time.time())
    components.html(f"""
        <!-- {benzersiz_id} -->
        <script>
        (function() {{
            const win = window.parent, doc = win.document;
            if (win.innerWidth <= 992) {{
                const kapat = () => {{
                    const sidebar = doc.querySelector('section[data-testid="stSidebar"]');
                    if (!sidebar || sidebar.getAttribute('aria-expanded') === 'false') return;
                    const closeBtn = doc.querySelector('[data-testid="stSidebarCollapseButton"] button') || doc.querySelector('button[aria-label="Close sidebar"]');
                    if (closeBtn) closeBtn.click();
                }};
                setTimeout(kapat, 60); setTimeout(kapat, 200);
            }}
        }})();
        </script>
    """, height=0)

if "basari_mesaji" in st.session_state:
    st.success(st.session_state["basari_mesaji"])
    st.toast(st.session_state["basari_mesaji"], icon="✅")
    del st.session_state["basari_mesaji"]

# Sadece sevkiyatın yapıldığı sekmede anlık evrak/zarf kutusunu göster; kapatılabilir olsun
if "son_sevkiyat_wa" in st.session_state:
    wa_bilgi = st.session_state["son_sevkiyat_wa"]
    if wa_bilgi.get("sekme") == aktif_sekme:
        with st.container(border=True):
            h_col1, h_col2 = st.columns([5, 1])
            with h_col1:
                st.markdown("#### 📲 Sevkiyat Evrakları (Çeki Listesi & Nakliyeci Zarfı)")
            with h_col2:
                if st.button("✖️ Kapat", key="btn_kapat_anlik_evrak", use_container_width=True):
                    del st.session_state["son_sevkiyat_wa"]
                    st.rerun()

            st.write(f"**Fiş No:** {wa_bilgi['fis_no']}  |  **Müşteri:** {wa_bilgi['firma']}  |  **Toplam:** {wa_bilgi['top_sayisi']} Top / {wa_bilgi['toplam_mt']:.2f} mt")

            anlik_ambar = st.text_input("🚚 Ambar / Nakliyeci Adı (Zarf için zorunlu) *", value=wa_bilgi.get("ambar", ""), placeholder="Örn: Bursa Anadolu Ambarı, Aras Kargo...", key="anlik_zarf_ambar")
            anlik_tel_ekle = st.checkbox("📞 Zarf üzerine telefon numarasını ekle", value=False, key="anlik_zarf_tel_ekle")
            anlik_adres_db, anlik_tel_db = musteri_tam_adres_bul(df_musteriler, wa_bilgi["firma"])
            anlik_tel_son = anlik_tel_db or wa_bilgi.get("telefon", "")

            if not anlik_ambar.strip():
                st.warning("⚠️ Zarf yazdırmak için yukarıdaki alana **Ambar / Nakliyeci Adı** girmelisiniz.")

            zc1, zc2 = st.columns(2)
            with zc1:
                whatsapp_pdf_gonder_butonu_ciz(wa_bilgi["pdf_bytes"], wa_bilgi["dosya_adi"], wa_bilgi["firma"], anlik_tel_son, "📲 WhatsApp PDF", "yeni_svk")
            with zc2:
                if anlik_ambar.strip():
                    zarf_pdf_anlik = pdf_zarf_olustur(anlik_ambar.strip(), wa_bilgi["firma"], anlik_adres_db, anlik_tel_son, wa_bilgi["top_sayisi"], telefon_ekle=anlik_tel_ekle)
                    zarf_dosya_anlik = f"Zarf_{wa_bilgi['fis_no']}.pdf"
                    zarf_yazdir_butonu_ciz(zarf_pdf_anlik, zarf_dosya_anlik, "✉️ Zarf Yazdır", "yeni_svk_zarf")
                else:
                    st.button("✉️ Zarf Yazdır (Ambar Adı Girin)", disabled=True, use_container_width=True, key="btn_anlik_zarf_pasif")
    else:
        del st.session_state["son_sevkiyat_wa"]

# === SEKME 1: BOYAHANE FİŞİ YÜKLE ===
if aktif_sekme == SEKMELER[0]:
    st.subheader("📸 Fotoğraftan Çeki Listesi İçeri Al")

    if "fis_uploader_key" not in st.session_state:
        st.session_state["fis_uploader_key"] = 0

    yuklenen_foto = st.file_uploader(
        "Boyahane çeki listesi fotoğrafını çek veya galeriden seç",
        type=["jpg", "jpeg", "png", "webp", "heic", "heif"],
        key=f"fis_uploader_{st.session_state['fis_uploader_key']}"
    )

    if yuklenen_foto is not None:
        foto_bytes = yuklenen_foto.getvalue()
        if foto_bytes:
            st.session_state["secili_fis_foto"] = {
                "bytes": foto_bytes,
                "ad": yuklenen_foto.name,
                "boyut_kb": round(len(foto_bytes) / 1024, 1)
            }

    if "secili_fis_foto" in st.session_state:
        foto_bilgi = st.session_state["secili_fis_foto"]
        fc_prev, fc_act = st.columns([1, 2])
        with fc_prev:
            try:
                st.image(foto_bilgi["bytes"], caption=f"{foto_bilgi['ad']} ({foto_bilgi['boyut_kb']} KB)", use_container_width=True)
            except Exception:
                st.info(f"📎 Seçili dosya: **{foto_bilgi['ad']}** ({foto_bilgi['boyut_kb']} KB)")
        with fc_act:
            if st.button("🔍 Fotoğrafı Oku ve Tabloya Çıkar", type="primary", use_container_width=True, key="btn_fisi_oku"):
                try:
                    with st.spinner("Yapay zeka fişteki barkod, metre ve kiloları okuyor..."):
                        st.session_state["okunan_fis"] = fisi_yapay_zeka_ile_oku(foto_bilgi["bytes"])
                except Exception as e:
                    st.error(f"⚠️ Fotoğraf okunurken hata oluştu, tekrar deneyin: {e}")

            if st.button("❌ Seçili Fotoğrafı Kaldır", use_container_width=True, key="btn_foto_temizle"):
                st.session_state.pop("secili_fis_foto", None)
                st.session_state.pop("okunan_fis", None)
                st.session_state["fis_uploader_key"] += 1
                st.rerun()

    if "okunan_fis" in st.session_state:
        fis = st.session_state["okunan_fis"]
        c_b1, c_b2, c_b3 = st.columns(3)
        with c_b1:
            b_ad = st.text_input("Boyahane Adı", value=str(fis.get("boyahane", "Fason Boyahane")).strip())
        with c_b2:
            okunan_kumas = st.text_input("Okunan Kumaş Cinsi", value=str(fis.get("kumas_cinsi", "")).strip())
        with c_b3:
            b_kod = st.text_input("Boyahane Renk Kodu", value=str(fis.get("boyahane_renk_kodu", "")).strip())

        eslesen = df_eslestirme[(df_eslestirme["boyahane"] == b_ad) & (df_eslestirme["boyahane_kodu"] == b_kod)]
        secili_renk_no, yeni_k_ad, yeni_r_ad = None, okunan_kumas, ""
        if not eslesen.empty:
            secili_renk_no = str(eslesen.iloc[0]["renk_no"])
            st.info(f"✅ Otomatik Eşleşti → Bizim Kartela Renk No: **{secili_renk_no}**")
        else:
            st.warning(f"⚠️ `{b_kod}` kodu sistemde kayıtlı değil. Hangi Kartela Renk No'ya ait olduğunu seçin veya yeni açın:")
            secenek = st.radio("Kartela Seçimi", ["Mevcut Karteladan Seç", "Yeni Kartela Renk No Aç"], horizontal=True)
            if secenek == "Mevcut Karteladan Seç" and not df_kartela.empty:
                liste = df_kartela["renk_no"].astype(str) + " - " + df_kartela["kalite_ad"] + " (" + df_kartela["renk_adi"] + ")"
                secili_renk_no = st.selectbox("Kartela Seç", liste).split(" - ")[0]
            else:
                c1, c2, c3 = st.columns(3)
                with c1: yeni_r_no = st.text_input("Bizim Renk No (Örn: 5321)")
                with c2: yeni_k_ad = st.text_input("Kalite Adı", value=okunan_kumas)
                with c3: yeni_r_ad = st.text_input("Renk Adı (Opsiyonel)")
                secili_renk_no = yeni_r_no.strip()

        ham_df = pd.DataFrame(fis.get("toplar", []))
        if "barkod" not in ham_df.columns:
            ham_df["barkod"] = ""
        if "metre" not in ham_df.columns:
            ham_df["metre"] = 0.0
        if "kg" not in ham_df.columns:
            ham_df["kg"] = 0.0
        ham_df = ham_df[["barkod", "metre", "kg"]]

        toplar_edit = st.data_editor(
            ham_df, num_rows="dynamic", use_container_width=True,
            column_config={
                "barkod": st.column_config.TextColumn("Barkod No"),
                "metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", step=0.1),
                "kg": st.column_config.NumberColumn("Kilo (kg)", format="%.2f", step=0.1),
            }
        )

        # --- ANLIK MÜKERRER FİŞ / BARKOD KONTROLÜ ---
        sistemde_var_olanlar, tablo_tekrarlar, barkodsuz_ayni = mukerrer_fis_kontrol(df_toplar, toplar_edit, b_ad, b_kod)

        if sistemde_var_olanlar:
            cakisan_ozet = ", ".join([
                f"{x['barkod']} (Top #{x['id']} - {x['durum']}" + (f" / Ekleyen: {x['ekleyen']}" if x['ekleyen'] else "") + ")"
                for x in sistemde_var_olanlar[:8]
            ])
            ek_not = f" ve {len(sistemde_var_olanlar) - 8} top daha" if len(sistemde_var_olanlar) > 8 else ""
            st.error(f"🚫 **MÜKERRER FİŞ / TOP UYARISI:** Bu fişteki **{len(sistemde_var_olanlar)} top** sisteme daha önce girilmiş! ({cakisan_ozet}{ek_not}). Mükerrer kayıt engellendi; yeni bir fiş yükleyin veya çakışan satırları tablodan silin.")
        elif tablo_tekrarlar:
            st.error(f"🚫 **TABLO İÇİNDE TEKRAR EDEN BARKOD:** Aynı barkod bu listede birden fazla kez geçiyor: **{', '.join(tablo_tekrarlar)}**. Tekrarlayan satırı silin.")
        elif barkodsuz_ayni:
            st.error(f"🚫 **MÜKERRER FİŞ UYARISI:** **{b_ad}** ({b_kod}) için birebir aynı metre listesine sahip bir fiş zaten sisteme girilmiş!")

        toplam_mt = float(pd.to_numeric(toplar_edit["metre"], errors="coerce").fillna(0).sum())
        toplam_kg = float(pd.to_numeric(toplar_edit["kg"], errors="coerce").fillna(0).sum())
        barkodlu_sayisi = sum(1 for b in toplar_edit["barkod"] if barkod_temizle(b) != "")
        st.write(f"**Toplam:** {len(toplar_edit)} Top ({barkodlu_sayisi} Barkodlu)  |  **{toplam_mt:.2f} mt**  |  **{toplam_kg:.2f} kg**  |  👤 **İşlemi Yapan:** {AKTIF_KULLANICI}")

        st.markdown("---")
        islem_yonu = st.radio("Bu mallar nereye gidecek?", ["📦 Depoya Al", "🚚 Doğrudan Müşteriye Sevk Et (Depoya Girmeden)"], horizontal=True)
        direkt_firma, yeni_musteri_mi, direkt_musteri_detay, direkt_fis_no, direkt_ambar = "", False, {}, "", ""
        depo_raf_no, depo_konum_notu = "", ""

        if islem_yonu.startswith("📦"):
            rc1, rc2 = st.columns([1, 2])
            with rc1:
                depo_raf_no = st.text_input("🗄️ Raf Numarası", placeholder="Örn: A-12, Raf 3...", key="fis_depo_raf")
            with rc2:
                depo_konum_notu = st.text_input("🪵 Palet / Konum Notu (Rafta değilse)", placeholder="Örn: Palet 2 üzeri, Giriş sağ palet...", key="fis_depo_not")
        else:
            dc1, dc2, dc3 = st.columns([2, 1, 1.5])
            with dc1:
                direkt_firma, yeni_musteri_mi, direkt_musteri_detay = musteri_secici_bileseni(df_musteriler, df_sevkiyat, "direkt", "Müşteri / Firma Seçin veya Adını Yazın")
            with dc2:
                direkt_fis_no = st.text_input("Sevkiyat Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="direkt_fis")
            with dc3:
                direkt_ambar = st.text_input("Ambar / Nakliyeci Adı", placeholder="Örn: Bursa Anadolu Ambarı...", key="direkt_ambar")

        buton_etiketi = "🚚 Onayla ve Doğrudan Müşteriye Sevk Et" if islem_yonu.startswith("🚚") else "✅ Onayla ve Stoğa Aktar"
        if st.button(buton_etiketi, type="primary", use_container_width=True):
            onbellegi_temizle()
            guncel_toplar_db = tum_verileri_yukle()["toplar"]
            son_sistemde_var, son_tablo_tekrar, son_barkodsuz_ayni = mukerrer_fis_kontrol(guncel_toplar_db, toplar_edit, b_ad, b_kod)

            if son_sistemde_var:
                cakisanlar_str = ", ".join([f"{x['barkod']} (Top #{x['id']})" for x in son_sistemde_var])
                st.error(f"❌ **İşlem Durduruldu (Mükerrer Kayıt):** Bu fiş ve bu barkodlu toplar zaten girilmiş → **{cakisanlar_str}**")
            elif son_tablo_tekrar:
                st.error(f"❌ **İşlem Durduruldu:** Tabloda mükerrer barkod var → **{', '.join(son_tablo_tekrar)}**")
            elif son_barkodsuz_ayni:
                st.error(f"❌ **İşlem Durduruldu (Mükerrer Fiş):** **{b_ad}** ({b_kod}) için aynı metre listesine sahip fiş zaten sisteme girilmiş!")
            elif not secili_renk_no:
                st.error("Lütfen bir Kartela Renk No belirleyin.")
            elif islem_yonu.startswith("🚚") and not direkt_firma:
                st.error("Doğrudan sevkiyat için Müşteri / Firma seçmeli veya yazmalısınız.")
            else:
                yeni_musteri_eklendi_notu = ""
                with st.spinner("Google Sheets'e işleniyor..."):
                    toplar_baslik_kontrol()
                    sevkiyat_baslik_kontrol()
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    if df_kartela.empty or secili_renk_no not in df_kartela["renk_no"].astype(str).values:
                        ws_kartela.append_row([secili_renk_no, yeni_k_ad, yeni_r_ad, ""], value_input_option="USER_ENTERED")
                        kalite_adi_pdf, renk_adi_pdf = yeni_k_ad, yeni_r_ad
                    else:
                        k_satir = df_kartela[df_kartela["renk_no"].astype(str) == str(secili_renk_no)].iloc[0]
                        kalite_adi_pdf, renk_adi_pdf = str(k_satir["kalite_ad"]), str(k_satir["renk_adi"])

                    if eslesen.empty:
                        ws_eslestirme.append_row([b_ad, b_kod, secili_renk_no], value_input_option="USER_ENTERED")
                    if islem_yonu.startswith("🚚") and direkt_firma:
                        if yeni_musteri_sisteme_kaydet(df_musteriler, direkt_firma, direkt_musteri_detay):
                            yeni_musteri_eklendi_notu = f" (🆕 '{direkt_firma}' yeni müşteri olarak sisteme eklendi!)"

                    son_id = int(pd.to_numeric(guncel_toplar_db["id"]).max()) if not guncel_toplar_db.empty else 0
                    son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                    tarih = datetime.now().strftime("%d.%m.%Y")
                    zaman_damgasi = simdi_damga()

                    yeni_top_satirlari, yeni_svk_satirlari, pdf_satirlari = [], [], []
                    eklenen_sayisi = 0
                    durum_metni = "Sevk Edildi" if islem_yonu.startswith("🚚") else "Depoda"
                    raf_temiz = str(depo_raf_no or "").strip() if islem_yonu.startswith("📦") else ""
                    not_temiz = str(depo_konum_notu or "").strip() if islem_yonu.startswith("📦") else ""

                    for _, r in toplar_edit.iterrows():
                        mt_val, kg_val, barkod_val = sayi_temizle(r["metre"]), sayi_temizle(r["kg"]), barkod_temizle(r.get("barkod", ""))
                        if mt_val > 0:
                            son_id += 1
                            eklenen_sayisi += 1
                            yeni_top_satirlari.append([
                                son_id, secili_renk_no, b_ad, b_kod,
                                tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), durum_metni,
                                barkod_val, AKTIF_KULLANICI, zaman_damgasi,
                                raf_temiz, not_temiz
                            ])
                            if islem_yonu.startswith("🚚"):
                                son_svk_id += 1
                                yeni_svk_satirlari.append([son_svk_id, direkt_fis_no.strip(), tarih, direkt_firma, secili_renk_no, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), son_id, AKTIF_KULLANICI, zaman_damgasi])
                                pdf_satirlari.append({"Barkod": barkod_val, "Kalite Adı": kalite_adi_pdf, "Renk No": str(secili_renk_no), "Renk Adı": renk_adi_pdf, "Metre (mt)": mt_val, "Kilo (kg)": kg_val})

                    ws_toplar.append_rows(yeni_top_satirlari, value_input_option="USER_ENTERED")
                    if yeni_svk_satirlari:
                        ws_sevkiyat.append_rows(yeni_svk_satirlari, value_input_option="USER_ENTERED")

                onbellegi_temizle()
                st.session_state.pop("okunan_fis", None)
                st.session_state.pop("secili_fis_foto", None)
                st.session_state["fis_uploader_key"] += 1
                if islem_yonu.startswith("🚚"):
                    ceki_df_anlik = pd.DataFrame(pdf_satirlari)
                    pdf_bytes_anlik = pdf_olustur(ceki_df_anlik, direkt_fis_no.strip(), direkt_firma, tarih)
                    guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in direkt_firma]).strip()
                    dosya_adi_anlik = f"Ceki_Listesi_{direkt_fis_no.strip()}_{guvenli_f}.pdf"
                    st.session_state["son_sevkiyat_wa"] = {
                        "sekme": aktif_sekme,
                        "fis_no": direkt_fis_no.strip(),
                        "firma": direkt_firma,
                        "telefon": direkt_musteri_detay.get("telefon", ""),
                        "ambar": direkt_ambar.strip(),
                        "top_sayisi": eklenen_sayisi,
                        "toplam_mt": toplam_mt,
                        "pdf_bytes": pdf_bytes_anlik,
                        "dosya_adi": dosya_adi_anlik
                    }
                    st.session_state["basari_mesaji"] = f"🚚 {eklenen_sayisi} Top ({toplam_mt:.2f} mt) **{AKTIF_KULLANICI}** tarafından doğrudan '{direkt_firma}' firmasına (Fiş No: {direkt_fis_no.strip()}) sevk edildi!{yeni_musteri_eklendi_notu}"
                else:
                    yer_bilgisi = ""
                    if raf_temiz or not_temiz:
                        yer_parcalar = [p for p in [f"Raf: {raf_temiz}" if raf_temiz else "", not_temiz] if p]
                        yer_bilgisi = f" — 📍 {' | '.join(yer_parcalar)}"
                    st.session_state["basari_mesaji"] = f"✅ **{AKTIF_KULLANICI}** tarafından stoğa aktarıldı! ({eklenen_sayisi} Top | {toplam_mt:.2f} mt | {toplam_kg:.2f} kg){yer_bilgisi}"
                st.rerun()

# === SEKME 2: STOK YÖNETİMİ ===
elif aktif_sekme == SEKMELER[1]:
    st.subheader("📦 Kalite Bazlı Top Listesi, Raf & Palet Yönetimi")

    # --- MÜŞTERİ CANLI STOK KATALOĞU LİNKİ & GİRİŞ RAPORU ---
    with st.expander("🔗 Müşteri Canlı Stok Kataloğu Linki & Giriş Raporu", expanded=False):
        st.markdown("**Müşteriye Gönderilecek Canlı Stok Kataloğu Linki**")
        st.caption("Kataloğa yalnızca kayıtlı müşterileriniz (telefon + şirket adı + kendi oluşturdukları şifre) girebilir.")
        musteri_katalog_link_paylas_ciz()

        st.markdown("---")
        st.markdown("**📊 Müşteri Katalog Giriş Raporu**")
        if df_katalog_giris.empty:
            st.info("Henüz müşteri kataloğuna giriş kaydı bulunmuyor.")
        else:
            rapor_df = df_katalog_giris[KATALOG_GIRIS_KOLONLARI].copy()
            for col in KATALOG_GIRIS_KOLONLARI:
                rapor_df[col] = rapor_df[col].fillna("").astype(str)

            ozet_ziyaret = (
                rapor_df.groupby(["firma_adi", "telefon"], as_index=False)
                .agg(
                    Ziyaret_Sayisi=("giris_id", "count"),
                    Ilk_Giris=("tarih_saat", "first"),
                    Son_Giris=("tarih_saat", "last"),
                    Durum=("kayitli_cari_durumu", "last")
                )
                .sort_values("Son_Giris", ascending=False)
                .reset_index(drop=True)
            )

            rm1, rm2 = st.columns(2)
            rm1.metric("Toplam Giriş Denemesi", f"{len(rapor_df)} Kayıt")
            rm2.metric("Farklı Müşteri / Firma", f"{len(ozet_ziyaret)} Firma")

            tab_son_girisler, tab_firma_ozet = st.tabs(["🕒 Kronolojik Giriş Kayıtları", "🏢 Müşteri Bazlı Özet"])
            with tab_son_girisler:
                kronolojik_df = rapor_df.iloc[::-1][["tarih_saat", "firma_adi", "telefon", "kayitli_cari_durumu"]].rename(columns={
                    "tarih_saat": "Giriş Tarihi / Saati",
                    "firma_adi": "Yazılan Firma Adı",
                    "telefon": "Telefon No",
                    "kayitli_cari_durumu": "Doğrulama Sonucu"
                })
                st.dataframe(kronolojik_df, use_container_width=True, hide_index=True)

            with tab_firma_ozet:
                st.dataframe(
                    ozet_ziyaret.rename(columns={
                        "firma_adi": "Yazılan Firma Adı",
                        "telefon": "Telefon No",
                        "Ziyaret_Sayisi": "Toplam Deneme",
                        "Ilk_Giris": "İlk Giriş",
                        "Son_Giris": "Son Giriş",
                        "Durum": "Son Doğrulama Sonucu"
                    }),
                    use_container_width=True,
                    hide_index=True
                )

    # --- HAZIR STOK LİSTESİ GÖRSELİ ---
    with st.expander("🖼️ Hazır Stok Listesi Görseli (Ürün & Renk Bazlı)", expanded=False):
        if not df_toplar.empty:
            dep_stok = df_toplar[df_toplar["durum"] == "Depoda"].copy()
            dep_stok["renk_no"] = dep_stok["renk_no"].astype(str).str.strip()
            dep_stok["metre_num"] = dep_stok["metre"].apply(sayi_temizle)
            dep_stok["kg_num"] = dep_stok["kg"].apply(sayi_temizle)

            k_map_ozet = df_kartela.copy()
            k_map_ozet["renk_no"] = k_map_ozet["renk_no"].astype(str).str.strip()
            dep_stok = dep_stok.merge(k_map_ozet[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
            dep_stok["kalite_ad"] = dep_stok["kalite_ad"].fillna("Diğer Kumaşlar")
            dep_stok["renk_adi"] = dep_stok["renk_adi"].fillna("")

            hazir_stok_ozet = (
                dep_stok.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False)
                .agg(Top=("id", "count"), Metre=("metre_num", "sum"), Kg=("kg_num", "sum"))
                .sort_values(["kalite_ad", "Metre"], ascending=[True, False])
                .reset_index(drop=True)
            )

            if hazir_stok_ozet.empty:
                st.info("Depoda şu an hazır stok bulunmuyor.")
            else:
                kalite_secenekleri_katalog = sorted(hazir_stok_ozet["kalite_ad"].unique().tolist())
                secilen_katalog_kaliteler = st.multiselect(
                    "Görsele dahil edilecek kumaş kaliteleri (Tümü seçili gelir)",
                    options=kalite_secenekleri_katalog,
                    default=kalite_secenekleri_katalog,
                    key="katalog_kalite_filtre"
                )
                filtreli_katalog_df = hazir_stok_ozet[hazir_stok_ozet["kalite_ad"].isin(secilen_katalog_kaliteler)].copy()

                if filtreli_katalog_df.empty:
                    st.warning("En az bir kumaş kalitesi seçin.")
                else:
                    stok_png_bytes = stok_katalog_gorseli_olustur(filtreli_katalog_df)
                    tarih_dosya = datetime.now().strftime("%Y%m%d")
                    stok_png_adi = f"Haccar_Tekstil_Hazir_Stok_{tarih_dosya}.png"

                    kg_c1, kg_c2 = st.columns([1.2, 1])
                    with kg_c1:
                        st.image(stok_png_bytes, caption="Hazır stok kartelası", use_container_width=True)
                    with kg_c2:
                        st.markdown("**İndir veya Paylaş**")
                        st.write("Depodaki güncel metreleri kumaş ve renk bazında özetler.")
                        st.download_button("📥 Stok Görselini İndir (PNG)", stok_png_bytes, stok_png_adi, "image/png", type="primary", use_container_width=True, key="btn_stok_png_indir")
                        st.markdown("")
                        whatsapp_gorsel_gonder_butonu_ciz(stok_png_bytes, stok_png_adi, "📲 WhatsApp'tan Görsel Gönder", "stok_katalog_wa")
        else:
            st.info("Henüz stok kaydı bulunmuyor.")

    with st.expander("➕ Manuel Yeni Top Ekle"):
        if df_kartela.empty:
            st.warning("Önce 'Özet, Kartela & Müşteriler' sekmesinden en az bir kartela kartı oluşturun.")
        else:
            kartela_secenekleri = df_kartela["renk_no"].astype(str) + " | " + df_kartela["kalite_ad"] + " (" + df_kartela["renk_adi"] + ")"
            m_kartela = st.selectbox("Kalite & Renk Seç", kartela_secenekleri, key="manuel_k")
            mc_b1, mc_b2 = st.columns(2)
            with mc_b1: m_boyahane = st.text_input("Boyahane / Kaynak", value="Manuel Giriş", key="manuel_b")
            with mc_b2: m_barkod = st.text_input("Barkod No (Varsa)", placeholder="Okutun veya yazın...", key="manuel_barkod")
            mc_mt, mc_kg = st.columns(2)
            with mc_mt: m_mt = st.number_input("Metre (mt)", min_value=0.0, step=0.5, format="%.2f", key="manuel_mt")
            with mc_kg: m_kg = st.number_input("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f", key="manuel_kg")
            mc_raf, mc_not = st.columns([1, 2])
            with mc_raf: m_raf = st.text_input("🗄️ Raf Numarası", placeholder="Örn: A-12, Raf 3...", key="manuel_raf")
            with mc_not: m_konum_notu = st.text_input("🪵 Palet / Konum Notu (Rafta değilse)", placeholder="Örn: Palet 2 üzeri, Giriş sağ palet...", key="manuel_konum_notu")

            if st.button("✅ Topu Stoğa Ekle", type="primary", use_container_width=True, key="btn_manuel_top_ekle"):
                temiz_m_barkod = barkod_temizle(m_barkod)
                mevcut_barkodlar = set(df_toplar["barkod"].apply(barkod_temizle).tolist()) if (not df_toplar.empty and "barkod" in df_toplar.columns) else set()
                if m_mt <= 0:
                    st.error("Metre 0'dan büyük olmalı.")
                elif temiz_m_barkod and temiz_m_barkod in mevcut_barkodlar:
                    st.error(f"❌ **{temiz_m_barkod}** barkodlu top sistemde zaten kayıtlı! Mükerrer top eklenemez.")
                else:
                    toplar_baslik_kontrol()
                    sec_r = m_kartela.split(" | ")[0].strip()
                    yeni_id = int(pd.to_numeric(df_toplar["id"]).max()) + 1 if not df_toplar.empty else 1
                    ws_toplar.append_row([
                        yeni_id, sec_r, m_boyahane.strip(), "-",
                        tr_sayi_yaz(m_mt), tr_sayi_yaz(m_kg), "Depoda",
                        temiz_m_barkod, AKTIF_KULLANICI, simdi_damga(),
                        m_raf.strip(), m_konum_notu.strip()
                    ], value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ ID#{yeni_id} ({m_mt:.2f} mt) **{AKTIF_KULLANICI}** tarafından stoğa eklendi!"
                    st.rerun()

    if df_toplar.empty:
        st.info("Henüz kayıtlı top bulunmuyor.")
    else:
        df_tam = df_toplar.copy()
        df_tam["id"] = pd.to_numeric(df_tam["id"])
        df_tam["renk_no"] = df_tam["renk_no"].astype(str)
        df_tam["metre"] = df_tam["metre"].apply(sayi_temizle)
        df_tam["kg"] = df_tam["kg"].apply(sayi_temizle)
        df_tam["barkod"] = df_tam["barkod"].apply(barkod_temizle) if "barkod" in df_tam.columns else ""
        df_tam["ekleyen"] = df_tam["ekleyen"].fillna("").astype(str) if "ekleyen" in df_tam.columns else ""
        df_tam["ekleme_tarihi"] = df_tam["ekleme_tarihi"].fillna("").astype(str) if "ekleme_tarihi" in df_tam.columns else ""
        df_tam["raf_no"] = df_tam["raf_no"].fillna("").astype(str) if "raf_no" in df_tam.columns else ""
        df_tam["konum_notu"] = df_tam["konum_notu"].fillna("").astype(str) if "konum_notu" in df_tam.columns else ""

        df_k_map = df_kartela.copy()
        df_k_map["renk_no"] = df_k_map["renk_no"].astype(str)
        df_tam = df_tam.merge(df_k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        df_tam["kalite_ad"] = df_tam["kalite_ad"].fillna("Tanımsız Kalite")
        df_tam["renk_adi"] = df_tam["renk_adi"].fillna("")

        fc1, fc2, fc3 = st.columns([1.5, 1, 1.5])
        with fc1:
            secili_kalite = st.selectbox("Kalite Filtrele", ["Tümü"] + sorted(df_tam["kalite_ad"].unique().tolist()))
        with fc2:
            secili_durum = st.selectbox("Durum Filtrele", ["Depoda", "Tümü", "Sevk Edildi"])
        with fc3:
            raf_palet_ara = st.text_input("🗄️ Raf / Palet / Barkod Ara", placeholder="Örn: A-12, Palet 2, barkod...", key="stok_raf_ara")

        maske = pd.Series(True, index=df_tam.index)
        if secili_kalite != "Tümü": maske &= (df_tam["kalite_ad"] == secili_kalite)
        if secili_durum != "Tümü": maske &= (df_tam["durum"] == secili_durum)
        if raf_palet_ara.strip():
            rq = tr_kucuk(raf_palet_ara.strip())
            maske &= (
                df_tam["raf_no"].apply(lambda x: rq in tr_kucuk(x)) |
                df_tam["konum_notu"].apply(lambda x: rq in tr_kucuk(x)) |
                df_tam["barkod"].apply(lambda x: rq in tr_kucuk(x)) |
                df_tam["renk_no"].apply(lambda x: rq in tr_kucuk(x))
            )
        gorunen_df = df_tam[maske].copy()

        m1, m2, m3 = st.columns(3)
        m1.metric("Listelenen Top", f"{len(gorunen_df)} Top")
        m2.metric("Toplam Metre", f"{float(gorunen_df['metre'].sum()):.2f} mt")
        m3.metric("Toplam Kilo", f"{float(gorunen_df['kg'].sum()):.2f} kg")

        duzenlenecek_kolonlar = ["id", "raf_no", "konum_notu", "barkod", "kalite_ad", "renk_no", "renk_adi", "boyahane", "boyahane_kodu", "metre", "kg", "durum", "ekleyen", "ekleme_tarihi"]
        duzenlenen = st.data_editor(
            gorunen_df[duzenlenecek_kolonlar], num_rows="dynamic" if ADMIN_MI else "fixed", use_container_width=True, hide_index=True,
            disabled=["id", "kalite_ad", "renk_adi", "ekleyen", "ekleme_tarihi"],
            column_config={
                "id": st.column_config.NumberColumn("Top ID", format="%d"),
                "raf_no": st.column_config.TextColumn("🗄️ Raf No"),
                "konum_notu": st.column_config.TextColumn("🪵 Palet / Konum Notu"),
                "barkod": st.column_config.TextColumn("Barkod No"),
                "kalite_ad": st.column_config.TextColumn("Kalite Adı"),
                "renk_no": st.column_config.SelectboxColumn("Renk No", options=df_k_map["renk_no"].tolist() if not df_k_map.empty else None),
                "renk_adi": st.column_config.TextColumn("Renk Adı"),
                "boyahane": st.column_config.TextColumn("Boyahane"),
                "boyahane_kodu": st.column_config.TextColumn("Boyahane Kodu"),
                "metre": st.column_config.NumberColumn("Metre (mt)", min_value=0.0, step=0.1, format="%.2f"),
                "kg": st.column_config.NumberColumn("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f"),
                "durum": st.column_config.SelectboxColumn("Durum", options=["Depoda", "Sevk Edildi"], default="Depoda"),
                "ekleyen": st.column_config.TextColumn("Giriş Yapan"),
                "ekleme_tarihi": st.column_config.TextColumn("Giriş Zamanı"),
            },
            key="stok_editor"
        )

        if st.button("💾 Değişiklikleri Google Sheets'e Kaydet", type="primary", use_container_width=True):
            with st.spinner("Stok tablosu güncelleniyor..."):
                toplar_baslik_kontrol()
                diger_satirlar = df_tam[~maske][TOPLAR_KOLONLARI].copy()
                guncel_parca = duzenlenen[TOPLAR_KOLONLARI].copy()
                guncel_parca = guncel_parca[guncel_parca["metre"].notna() & (pd.to_numeric(guncel_parca["metre"], errors="coerce") > 0)]

                mevcut_max_id = int(df_tam["id"].max()) if not df_tam.empty else 0
                for idx, row in guncel_parca.iterrows():
                    if pd.isna(row["id"]) or str(row["id"]).strip() == "":
                        mevcut_max_id += 1
                        guncel_parca.at[idx, "id"] = mevcut_max_id
                    if pd.isna(row["durum"]) or str(row["durum"]).strip() == "":
                        guncel_parca.at[idx, "durum"] = "Depoda"
                    if pd.isna(row["ekleyen"]) or str(row["ekleyen"]).strip() == "":
                        guncel_parca.at[idx, "ekleyen"] = AKTIF_KULLANICI
                    if pd.isna(row["ekleme_tarihi"]) or str(row["ekleme_tarihi"]).strip() == "":
                        guncel_parca.at[idx, "ekleme_tarihi"] = simdi_damga()

                birlesik = pd.concat([diger_satirlar, guncel_parca], ignore_index=True)
                birlesik["id"] = pd.to_numeric(birlesik["id"]).astype(int)
                birlesik = birlesik.sort_values("id")

                satirlar_listesi = [TOPLAR_KOLONLARI]
                for _, r in birlesik.iterrows():
                    satirlar_listesi.append([
                        int(r["id"]), str(r["renk_no"]).strip(),
                        str(r["boyahane"] if pd.notna(r["boyahane"]) else "").strip(),
                        str(r["boyahane_kodu"] if pd.notna(r["boyahane_kodu"]) else "").strip(),
                        tr_sayi_yaz(r["metre"]), tr_sayi_yaz(r["kg"]), str(r["durum"]).strip(),
                        barkod_temizle(r.get("barkod", "")),
                        metin_hucre_temizle(r.get("ekleyen", "")),
                        metin_hucre_temizle(r.get("ekleme_tarihi", "")),
                        metin_hucre_temizle(r.get("raf_no", "")),
                        metin_hucre_temizle(r.get("konum_notu", ""))
                    ])
                ws_toplar.clear()
                ws_toplar.update("A1", satirlar_listesi, value_input_option="USER_ENTERED")
            onbellegi_temizle()
            st.session_state["basari_mesaji"] = "✅ Stok tablosundaki tüm değişiklikler başarıyla kaydedildi!"
            st.rerun()

# === SEKME 3: SEVKİYAT YAP (KAMERA BARKOD + SARI VURGULU MANUEL TOP SEÇİMİ) ===
elif aktif_sekme == SEKMELER[2]:
    st.subheader("🚚 Müşteriye Sevkiyat Çıkışı")
    if df_toplar.empty:
        st.info("Depoda stok bulunmuyor.")
    else:
        df_toplar["id_str"] = df_toplar["id"].astype(str).str.strip()
        df_toplar["metre"] = df_toplar["metre"].apply(sayi_temizle)
        df_toplar["kg"] = df_toplar["kg"].apply(sayi_temizle)
        df_toplar["barkod_temiz"] = df_toplar["barkod"].apply(barkod_temizle) if "barkod" in df_toplar.columns else ""
        df_toplar["raf_no"] = df_toplar["raf_no"].fillna("").astype(str).str.strip() if "raf_no" in df_toplar.columns else ""
        df_toplar["konum_notu"] = df_toplar["konum_notu"].fillna("").astype(str).str.strip() if "konum_notu" in df_toplar.columns else ""

        depoda = df_toplar[df_toplar["durum"] == "Depoda"].copy()
        depoda["renk_no"] = depoda["renk_no"].astype(str)
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
        depoda = depoda.merge(df_kartela[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        depoda["kalite_ad"] = depoda["kalite_ad"].fillna("Tanımsız Kalite")
        depoda["renk_adi"] = depoda["renk_adi"].fillna("")

        if depoda.empty:
            st.warning("Depoda sevk edilecek top kalmadı.")
        else:
            if "svk_sepet_idler" not in st.session_state:
                st.session_state["svk_sepet_idler"] = []
            depoda_id_set = set(depoda["id_str"].tolist())
            st.session_state["svk_sepet_idler"] = [tid for tid in st.session_state["svk_sepet_idler"] if tid in depoda_id_set]

            c1, c2, c3 = st.columns([2, 1, 1.5])
            with c1:
                firma, yeni_svk_musteri, svk_musteri_detay = musteri_secici_bileseni(df_musteriler, df_sevkiyat, "svk", "1. Müşteri / Firma Seçin veya Adını Yazın")
            with c2:
                fis_no = st.text_input("Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="svk_fis_no")
            with c3:
                svk_ambar_adi = st.text_input("Ambar / Nakliyeci", placeholder="Örn: Bursa Ambar...", key="svk_ambar_adi")

            with st.expander("📷 Barkod Okutarak Top Ekle (Kamera / El Terminali)", expanded=False):
                kamera_barkod_tarayici_ciz()

                def barkod_giris_islendi():
                    girilen = barkod_temizle(st.session_state.get("svk_barkod_input", ""))
                    if not girilen:
                        return
                    st.session_state["svk_barkod_input"] = ""
                    eslesen_depoda = depoda[depoda["barkod_temiz"] == girilen]
                    if not eslesen_depoda.empty:
                        bulunan_id = str(eslesen_depoda.iloc[0]["id_str"])
                        if bulunan_id in st.session_state["svk_sepet_idler"]:
                            st.session_state["barkod_uyari"] = ("warning", f"⚠️ **{girilen}** barkodlu top (ID #{bulunan_id}) zaten sepette!")
                        else:
                            st.session_state["svk_sepet_idler"].append(bulunan_id)
                            k_bilgi = eslesen_depoda.iloc[0]["kalite_ad"]
                            mt_bilgi = float(eslesen_depoda.iloc[0]["metre"])
                            st.session_state["barkod_uyari"] = ("success", f"✅ Sepete Eklendi: **{girilen}** ({k_bilgi} - {mt_bilgi:.2f} mt)")
                            if "svk_aktif_filtre" in st.session_state:
                                del st.session_state["svk_aktif_filtre"]
                    else:
                        sevk_kontrol = df_toplar[(df_toplar["barkod_temiz"] == girilen) & (df_toplar["durum"] != "Depoda")]
                        if not sevk_kontrol.empty:
                            st.session_state["barkod_uyari"] = ("error", f"❌ **{girilen}** barkodlu top daha önce sevk edilmiş!")
                        else:
                            st.session_state["barkod_uyari"] = ("error", f"❌ **{girilen}** barkodu depodaki toplar arasında bulunamadı! Aşağıdan manuel seçebilirsiniz.")

                st.text_input("Okunan / Girilen Barkod No", placeholder="Kamera otomatik doldurur veya barkodu yazıp Enter'a basın...", key="svk_barkod_input", on_change=barkod_giris_islendi)

                if "barkod_uyari" in st.session_state:
                    tip, mesaj = st.session_state["barkod_uyari"]
                    if tip == "success": st.success(mesaj)
                    elif tip == "warning": st.warning(mesaj)
                    else: st.error(mesaj)
                    del st.session_state["barkod_uyari"]

            st.markdown("#### 📋 Manuel Top Seçimi")
            sc1, sc2 = st.columns(2)
            with sc1:
                sec_svk_kalite = st.selectbox("Kumaş Kalitesi", sorted(depoda["kalite_ad"].unique().tolist()))
            with sc2:
                kalite_stok = depoda[depoda["kalite_ad"] == sec_svk_kalite].copy()
                kalite_stok["renk_secenek"] = kalite_stok["renk_no"] + (" (" + kalite_stok["renk_adi"] + ")").where(kalite_stok["renk_adi"] != "", "")
                sec_svk_renk = st.selectbox("Renk", ["Tümü"] + sorted(kalite_stok["renk_secenek"].unique().tolist()))

            filtrelenmis_stok = kalite_stok[kalite_stok["renk_no"] == sec_svk_renk.split(" (")[0].strip()].copy() if sec_svk_renk != "Tümü" else kalite_stok.copy()
            filtre_anahtari = f"{sec_svk_kalite}_{sec_svk_renk}"
            mevcut_idler_listesi = pd.to_numeric(filtrelenmis_stok["id"]).astype(int).tolist()
            sepet_int_set = {int(x) for x in st.session_state["svk_sepet_idler"] if str(x).isdigit()}

            if st.session_state.get("svk_aktif_filtre") != filtre_anahtari or set(st.session_state.get("svk_aktif_idler_map", [])) != set(mevcut_idler_listesi):
                st.session_state["svk_aktif_filtre"] = filtre_anahtari
                st.session_state["svk_aktif_idler_map"] = mevcut_idler_listesi
                st.session_state["svk_tumunu_sec_chk"] = all(tid in sepet_int_set for tid in mevcut_idler_listesi) and len(mevcut_idler_listesi) > 0

                renk_kisa_etiket = [
                    f"{r_no} {r_ad}".strip() if r_ad else str(r_no)
                    for r_no, r_ad in zip(filtrelenmis_stok["renk_no"].values, filtrelenmis_stok["renk_adi"].values)
                ]
                barkod_kisa_etiket = [
                    b if b else f"#{tid}"
                    for b, tid in zip(filtrelenmis_stok["barkod_temiz"].values, mevcut_idler_listesi)
                ]
                yer_etiketleri = [
                    " | ".join([p for p in [f"Raf:{rf}" if rf else "", kn] if p]) or "-"
                    for rf, kn in zip(filtrelenmis_stok["raf_no"].values, filtrelenmis_stok["konum_notu"].values)
                ]
                st.session_state["svk_tablo_df"] = pd.DataFrame({
                    "Seç": [tid in sepet_int_set for tid in mevcut_idler_listesi],
                    "Metre": filtrelenmis_stok["metre"].values,
                    "Renk": renk_kisa_etiket,
                    "Raf / Konum": yer_etiketleri,
                    "Barkod / Top": barkod_kisa_etiket,
                })

            def tumunu_sec_degisti():
                durum = st.session_state["svk_tumunu_sec_chk"]
                df_tmp = st.session_state["svk_tablo_df"].copy()
                df_tmp["Seç"] = durum
                st.session_state["svk_tablo_df"] = df_tmp
                guncel_sepet = set(st.session_state["svk_sepet_idler"])
                for tid in st.session_state.get("svk_aktif_idler_map", []):
                    if durum: guncel_sepet.add(str(tid))
                    else: guncel_sepet.discard(str(tid))
                st.session_state["svk_sepet_idler"] = list(guncel_sepet)
                if "svk_editor_widget" in st.session_state:
                    del st.session_state["svk_editor_widget"]

            toplam_filt_mt = float(filtrelenmis_stok["metre"].sum())
            st.checkbox(f"Tümünü Seç ({len(mevcut_idler_listesi)} Top — {toplam_filt_mt:.2f} mt)", key="svk_tumunu_sec_chk", on_change=tumunu_sec_degisti)
            kompakt_yukseklik = min(320, max(125, 38 + len(st.session_state["svk_tablo_df"]) * 35))

            def secili_satiri_sari_boya(row):
                if bool(row.get("Seç", False)):
                    return ["background-color: #FEF08A; color: #713F12; font-weight: 600;"] * len(row)
                return [""] * len(row)

            styler_tablo = st.session_state["svk_tablo_df"].style.apply(secili_satiri_sari_boya, axis=1)

            duzenlenen_secim = st.data_editor(
                styler_tablo, use_container_width=True, hide_index=True, height=kompakt_yukseklik,
                disabled=["Metre", "Renk", "Raf / Konum", "Barkod / Top"],
                column_config={
                    "Seç": st.column_config.CheckboxColumn("Seç", default=False, width="small"),
                    "Metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", width="small"),
                    "Renk": st.column_config.TextColumn("Renk", width="medium"),
                    "Raf / Konum": st.column_config.TextColumn("Raf / Konum", width="small"),
                    "Barkod / Top": st.column_config.TextColumn("Barkod / Top", width="small"),
                },
                key="svk_editor_widget"
            )

            aktif_idler_sirali = [str(x) for x in st.session_state.get("svk_aktif_idler_map", [])]
            secili_bayraklar = duzenlenen_secim["Seç"].tolist()
            tablo_secililer_str = {
                aktif_idler_sirali[i]
                for i in range(min(len(aktif_idler_sirali), len(secili_bayraklar)))
                if secili_bayraklar[i]
            }
            yeni_sepet = [tid for tid in st.session_state["svk_sepet_idler"] if tid not in aktif_idler_sirali]
            for tid in aktif_idler_sirali:
                if tid in tablo_secililer_str:
                    yeni_sepet.append(tid)

            if st.session_state["svk_tablo_df"]["Seç"].tolist() != secili_bayraklar:
                st.session_state["svk_tablo_df"]["Seç"] = secili_bayraklar
                st.session_state["svk_sepet_idler"] = yeni_sepet
                st.rerun()

            st.session_state["svk_sepet_idler"] = yeni_sepet

            secili_idler = st.session_state["svk_sepet_idler"]
            sepet_df = depoda[depoda["id_str"].isin(secili_idler)].copy()

            st.markdown("---")
            st.markdown("#### 🛒 Sevk Sepeti")

            if not sepet_df.empty:
                st.success(f"🛒 **Seçilen:** {len(sepet_df)} Top  |  **{float(sepet_df['metre'].sum()):.2f} mt**  |  **{float(sepet_df['kg'].sum()):.2f} kg**")
                sepet_yer = [
                    " | ".join([p for p in [f"Raf:{rf}" if rf else "", kn] if p]) or "-"
                    for rf, kn in zip(sepet_df["raf_no"].values, sepet_df["konum_notu"].values)
                ]
                st.dataframe(pd.DataFrame({
                    "Metre (mt)": sepet_df["metre"],
                    "Kalite": sepet_df["kalite_ad"],
                    "Renk": sepet_df["renk_no"] + (" " + sepet_df["renk_adi"]).where(sepet_df["renk_adi"] != "", ""),
                    "Raf / Konum": sepet_yer,
                    "Barkod": sepet_df["barkod_temiz"].replace("", "-"),
                }), use_container_width=True, hide_index=True)

                if st.button("🧹 Sepeti Temizle", use_container_width=True, key="btn_sepet_temizle"):
                    st.session_state["svk_sepet_idler"] = []
                    if "svk_aktif_filtre" in st.session_state:
                        del st.session_state["svk_aktif_filtre"]
                    st.rerun()
            else:
                st.info("Sepet boş. Yukarıdaki listeden kutucuklara dokunarak topları seçin.")

            parca_kesim = st.checkbox("Tek toptan parça kesilecek")
            kesilecek_mt = 0.0
            if parca_kesim and len(sepet_df) == 1:
                tek_mt = float(sepet_df.iloc[0]["metre"])
                kesilecek_mt = st.number_input("Kesilecek Metre", min_value=0.1, max_value=tek_mt, step=1.0)

            if st.button("🚚 Sevkiyatı Onayla", type="primary", use_container_width=True):
                if not firma or sepet_df.empty:
                    st.error("Müşteri seçimi ve en az 1 top eklenmesi zorunludur.")
                else:
                    yeni_musteri_eklendi_notu = ""
                    with st.spinner("Sevkiyat işleniyor..."):
                        sevkiyat_baslik_kontrol()
                        if firma and yeni_musteri_sisteme_kaydet(df_musteriler, firma, svk_musteri_detay):
                            yeni_musteri_eklendi_notu = f" (🆕 '{firma}' yeni müşteri olarak sisteme eklendi!)"

                        tarih = datetime.now().strftime("%d.%m.%Y")
                        zaman_damgasi = simdi_damga()
                        son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                        svk_rows, pdf_satirlari, guncellenecek_hucreler = [], [], []
                        tum_idler = ws_toplar.col_values(1)

                        for hedef_id in secili_idler:
                            eslesen_satirlar = depoda[depoda["id_str"] == str(hedef_id)]
                            if eslesen_satirlar.empty:
                                continue
                            satir = eslesen_satirlar.iloc[0]
                            satir_no = tum_idler.index(str(hedef_id)) + 1

                            if parca_kesim and len(secili_idler) == 1 and kesilecek_mt < float(satir["metre"]):
                                oran = kesilecek_mt / float(satir["metre"])
                                svk_mt = round(kesilecek_mt, 2)
                                svk_kg = round(float(satir["kg"]) * oran, 2)
                                guncellenecek_hucreler.append(gspread.Cell(satir_no, 5, tr_sayi_yaz(round(float(satir["metre"]) - svk_mt, 2))))
                                guncellenecek_hucreler.append(gspread.Cell(satir_no, 6, tr_sayi_yaz(round(float(satir["kg"]) - svk_kg, 2))))
                            else:
                                svk_mt, svk_kg = float(satir["metre"]), float(satir["kg"])
                                guncellenecek_hucreler.append(gspread.Cell(satir_no, 7, "Sevk Edildi"))

                            son_svk_id += 1
                            svk_rows.append([son_svk_id, fis_no.strip(), tarih, firma, satir["renk_no"], tr_sayi_yaz(svk_mt), tr_sayi_yaz(svk_kg), int(hedef_id), AKTIF_KULLANICI, zaman_damgasi])
                            pdf_satirlari.append({"Barkod": str(satir["barkod_temiz"]), "Kalite Adı": str(satir["kalite_ad"]), "Renk No": str(satir["renk_no"]), "Renk Adı": str(satir["renk_adi"]), "Metre (mt)": svk_mt, "Kilo (kg)": svk_kg})

                        if guncellenecek_hucreler:
                            ws_toplar.update_cells(guncellenecek_hucreler, value_input_option="USER_ENTERED")
                        ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")

                    onbellegi_temizle()
                    st.session_state["svk_sepet_idler"] = []
                    if "svk_aktif_filtre" in st.session_state:
                        del st.session_state["svk_aktif_filtre"]

                    ceki_df_anlik = pd.DataFrame(pdf_satirlari)
                    pdf_bytes_anlik = pdf_olustur(ceki_df_anlik, fis_no.strip(), firma, tarih)
                    guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma]).strip()
                    dosya_adi_anlik = f"Ceki_Listesi_{fis_no.strip()}_{guvenli_f}.pdf"

                    st.session_state["son_sevkiyat_wa"] = {
                        "sekme": aktif_sekme,
                        "fis_no": fis_no.strip(),
                        "firma": firma,
                        "telefon": svk_musteri_detay.get("telefon", ""),
                        "ambar": svk_ambar_adi.strip(),
                        "top_sayisi": len(ceki_df_anlik),
                        "toplam_mt": float(ceki_df_anlik["Metre (mt)"].sum()),
                        "pdf_bytes": pdf_bytes_anlik,
                        "dosya_adi": dosya_adi_anlik
                    }
                    st.session_state["basari_mesaji"] = f"✅ Sevkiyat (Fiş No: {fis_no.strip()} → {firma}) **{AKTIF_KULLANICI}** tarafından tamamlandı!{yeni_musteri_eklendi_notu}"
                    st.rerun()

# === SEKME 4: ÇEKİ LİSTESİ ===
elif aktif_sekme == SEKMELER[3]:
    st.subheader("📄 Müşteri Çeki Listeleri")
    if df_sevkiyat.empty:
        st.info("Henüz kesilmiş sevkiyat fişi yok.")
    else:
        svk_tam = df_sevkiyat.copy()
        svk_tam["renk_no"] = svk_tam["renk_no"].astype(str)
        svk_tam["metre_num"] = svk_tam["metre"].apply(sayi_temizle)
        svk_tam["kg_num"] = svk_tam["kg"].apply(sayi_temizle)
        svk_tam["sevk_eden"] = svk_tam["sevk_eden"].fillna("").astype(str) if "sevk_eden" in svk_tam.columns else ""
        svk_tam["islem_zamani"] = svk_tam["islem_zamani"].fillna("").astype(str) if "islem_zamani" in svk_tam.columns else ""
        svk_tam["top_id_str"] = svk_tam["top_id"].fillna("").astype(str).str.strip() if "top_id" in svk_tam.columns else ""

        top_barkod_map = {}
        if not df_toplar.empty and "id" in df_toplar.columns and "barkod" in df_toplar.columns:
            for _, tr in df_toplar.iterrows():
                tid_k = metin_hucre_temizle(tr.get("id", ""))
                if tid_k:
                    top_barkod_map[tid_k] = barkod_temizle(tr.get("barkod", ""))
        svk_tam["barkod_str"] = svk_tam["top_id_str"].map(top_barkod_map).fillna("")

        k_map = df_kartela.copy()
        k_map["renk_no"] = k_map["renk_no"].astype(str)
        svk_tam = svk_tam.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        svk_tam["kalite_ad"] = svk_tam["kalite_ad"].fillna("-")
        svk_tam["renk_adi"] = svk_tam["renk_adi"].fillna("")

        ozet_liste = []
        for fis_no_grp, grp in svk_tam.groupby("fis_no", sort=False):
            tarih_str = str(grp["tarih"].iloc[0])
            tarih_dt = pd.to_datetime(tarih_str, format="%d.%m.%Y", errors="coerce")
            yapanlar = sorted({x.strip() for x in grp["sevk_eden"].tolist() if x.strip()})
            zamanlar = [x.strip() for x in grp["islem_zamani"].tolist() if x.strip()]
            ozet_liste.append({
                "Tarih": tarih_dt if pd.notna(tarih_dt) else pd.NaT,
                "Tarih_Metin": tarih_str,
                "Fiş No": str(fis_no_grp),
                "Müşteri / Firma": str(grp["firma"].iloc[0]),
                "Kumaşlar": ", ".join(sorted(grp["kalite_ad"].unique().tolist())),
                "Renkler": ", ".join(sorted(grp["renk_no"].unique().tolist())),
                "Top": len(grp),
                "Metre (mt)": round(float(grp["metre_num"].sum()), 2),
                "Kilo (kg)": round(float(grp["kg_num"].sum()), 2),
                "Sevk Eden": ", ".join(yapanlar) if yapanlar else "-",
                "İşlem Zamanı": zamanlar[-1] if zamanlar else tarih_str,
            })

        fis_ozet_df = pd.DataFrame(ozet_liste).iloc[::-1].reset_index(drop=True)
        arama_metni = st.text_input("🔍 Çeki Listesi Ara (Müşteri, kumaş, renk, fiş no veya personel)", placeholder="Örn: İpekyol, Tafta, 5321, Emir...", key="ceki_arama")

        if arama_metni.strip():
            q = tr_kucuk(arama_metni.strip())
            maske_arama = (
                fis_ozet_df["Müşteri / Firma"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Kumaşlar"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Renkler"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Fiş No"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Sevk Eden"].apply(lambda x: q in tr_kucuk(x))
            )
            gosterilen_fisler = fis_ozet_df[maske_arama].reset_index(drop=True)
        else:
            gosterilen_fisler = fis_ozet_df.copy()

        if gosterilen_fisler.empty:
            st.warning("Aramanızla eşleşen çeki listesi bulunamadı.")
        else:
            secim_olayi = st.dataframe(
                gosterilen_fisler[["Tarih", "Fiş No", "Müşteri / Firma", "Kumaşlar", "Top", "Metre (mt)", "Sevk Eden"]],
                use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row",
                column_config={
                    "Tarih": st.column_config.DateColumn("Tarih", format="DD.MM.YYYY", width="small"),
                    "Fiş No": st.column_config.TextColumn("Fiş No", width="small"),
                    "Müşteri / Firma": st.column_config.TextColumn("Müşteri / Firma", width="medium"),
                    "Kumaşlar": st.column_config.TextColumn("Kumaşlar", width="large"),
                    "Top": st.column_config.NumberColumn("Top", format="%d", width="small"),
                    "Metre (mt)": st.column_config.NumberColumn("Metre (mt)", format="%.2f", width="small"),
                    "Sevk Eden": st.column_config.TextColumn("Sevk Eden", width="small"),
                },
                key="ceki_tablosu_secim"
            )

            secili_indeksler = secim_olayi.selection.rows if secim_olayi and secim_olayi.selection else []
            if not secili_indeksler or secili_indeksler[0] >= len(gosterilen_fisler):
                st.info("👆 Detaylarını görmek ve PDF / zarf yazdırmak için yukarıdaki tablodan bir çeki listesi seçin.")
            else:
                secili_idx = secili_indeksler[0]
                secili_fis_satiri = gosterilen_fisler.iloc[secili_idx]
                sec_fis_no = secili_fis_satiri["Fiş No"]
                firma_adi_secili = secili_fis_satiri["Müşteri / Firma"]
                tarih_secili = secili_fis_satiri["Tarih_Metin"]
                sevk_eden_secili = secili_fis_satiri["Sevk Eden"]
                zaman_secili = secili_fis_satiri["İşlem Zamanı"]
                musteri_adres_secili, musteri_tel_secili = musteri_tam_adres_bul(df_musteriler, firma_adi_secili)

                st.markdown("---")
                st.markdown(f"#### 📋 Fiş #{sec_fis_no} — **{firma_adi_secili}** ({tarih_secili})")
                st.caption(f"👤 **Sevk Eden:** {sevk_eden_secili}  |  🕒 **İşlem Zamanı:** {zaman_secili}")

                y_col1, y_col2 = st.columns(2)
                with y_col1:
                    if st.button("✏️ Düzenle", use_container_width=True, key="btn_duzenle_tetik"):
                        if st.session_state.get("duzenleme_modu_fis") == sec_fis_no: del st.session_state["duzenleme_modu_fis"]
                        else:
                            st.session_state["duzenleme_modu_fis"] = sec_fis_no
                            st.session_state.pop("iptal_onay_fis", None)
                with y_col2:
                    if st.button("🗑️ Sil / İptal", use_container_width=True, key="btn_iptal_tetik"):
                        st.session_state["iptal_onay_fis"] = sec_fis_no
                        st.session_state.pop("duzenleme_modu_fis", None)

                if st.session_state.get("iptal_onay_fis") == sec_fis_no:
                    st.warning(f"⚠️ **{sec_fis_no}** numaralı çeki listesini iptal ettiğinizde içindeki toplar stoğa ('Depoda') geri eklenecektir.")
                    oc1, oc2 = st.columns(2)
                    with oc1:
                        if st.button("✅ Evet, İptal Et", type="primary", use_container_width=True, key="btn_iptal_onayla"):
                            iade_adedi = ceki_listesi_iptal_ve_stoga_iade(sec_fis_no)
                            onbellegi_temizle()
                            del st.session_state["iptal_onay_fis"]
                            st.session_state["basari_mesaji"] = f"♻️ Fiş No **{sec_fis_no}** ({AKTIF_KULLANICI} tarafından) iptal edildi ve **{iade_adedi} top** stoğa geri eklendi!"
                            st.rerun()
                    with oc2:
                        if st.button("❌ Vazgeç", use_container_width=True, key="btn_iptal_vazgec"):
                            del st.session_state["iptal_onay_fis"]
                            st.rerun()

                detay = svk_tam[svk_tam["fis_no"] == sec_fis_no].copy()

                if st.session_state.get("duzenleme_modu_fis") == sec_fis_no:
                    with st.container(border=True):
                        st.markdown("#### ✏️ Çeki Listesi Düzenleme")
                        dc1, dc2, dc3 = st.columns([2, 1, 1])
                        with dc1: duz_firma, duz_yeni_mi, duz_yeni_detay = musteri_secici_bileseni(df_musteriler, df_sevkiyat, f"duz_{sec_fis_no}", "Müşteri / Firma", firma_adi_secili)
                        with dc2: duz_fis_no = st.text_input("Fiş No", value=sec_fis_no, key=f"duz_fis_no_{sec_fis_no}")
                        with dc3: duz_tarih = st.text_input("Tarih", value=tarih_secili, key=f"duz_tarih_{sec_fis_no}")

                        duz_tablo_ham = pd.DataFrame({
                            "svk_id": detay["id"].values,
                            "top_id": detay["top_id"].values if "top_id" in detay.columns else [""] * len(detay),
                            "Barkod": detay["barkod_str"].values,
                            "Kalite Adı": detay["kalite_ad"].values,
                            "Renk No": detay["renk_no"].values,
                            "Metre (mt)": detay["metre_num"].values,
                            "Kilo (kg)": detay["kg_num"].values,
                        })
                        duzenlenen_kalemler = st.data_editor(
                            duz_tablo_ham, num_rows="dynamic", use_container_width=True, hide_index=True,
                            disabled=["svk_id", "top_id", "Barkod", "Kalite Adı"],
                            column_config={
                                "Renk No": st.column_config.SelectboxColumn("Renk No", options=k_map["renk_no"].tolist() if not k_map.empty else None),
                                "Metre (mt)": st.column_config.NumberColumn("Metre (mt)", min_value=0.1, step=0.1, format="%.2f"),
                                "Kilo (kg)": st.column_config.NumberColumn("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f"),
                            },
                            key=f"ceki_duzenle_editor_{sec_fis_no}"
                        )

                        eklenecek_top_idler = []
                        depodaki_bos_toplar = df_toplar[df_toplar["durum"] == "Depoda"].copy() if not df_toplar.empty else pd.DataFrame()
                        if not depodaki_bos_toplar.empty:
                            depodaki_bos_toplar["renk_no"] = depodaki_bos_toplar["renk_no"].astype(str)
                            depodaki_bos_toplar = depodaki_bos_toplar.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
                            depodaki_bos_toplar["kalite_ad"] = depodaki_bos_toplar["kalite_ad"].fillna("Tanımsız")
                            depodaki_bos_toplar["etiket"] = "Top #" + depodaki_bos_toplar["id"].astype(str) + " | " + depodaki_bos_toplar["kalite_ad"] + " (" + depodaki_bos_toplar["renk_no"] + ") - " + depodaki_bos_toplar["metre"].astype(str) + " mt"
                            secilen_ek = st.multiselect("➕ Depodan Yeni Top Ekle (Opsiyonel)", options=depodaki_bos_toplar["etiket"].tolist(), key=f"ceki_ek_top_{sec_fis_no}")
                            eklenecek_top_idler = [e.split(" | ")[0].replace("Top #", "").strip() for e in secilen_ek]

                        kb1, kb2 = st.columns(2)
                        with kb1:
                            if st.button("💾 Kaydet", type="primary", use_container_width=True, key=f"btn_duz_kaydet_{sec_fis_no}"):
                                if not duz_firma or not duz_fis_no.strip():
                                    st.error("Müşteri adı ve Fiş No boş bırakılamaz.")
                                else:
                                    yeni_mus_not = ""
                                    if duz_firma and yeni_musteri_sisteme_kaydet(df_musteriler, duz_firma, duz_yeni_detay):
                                        yeni_mus_not = f" (🆕 '{duz_firma}' yeni müşteri olarak sisteme eklendi!)"
                                    iade_ed, eklenen = ceki_listesi_guncelle(sec_fis_no, duz_fis_no, duz_firma, duz_tarih, duzenlenen_kalemler, eklenecek_top_idler)
                                    onbellegi_temizle()
                                    del st.session_state["duzenleme_modu_fis"]
                                    st.session_state["basari_mesaji"] = f"✅ Çeki listesi (**{duz_fis_no.strip()}**) **{AKTIF_KULLANICI}** tarafından güncellendi!{yeni_mus_not}"
                                    st.rerun()
                        with kb2:
                            if st.button("❌ İptal", use_container_width=True, key=f"btn_duz_iptal_{sec_fis_no}"):
                                del st.session_state["duzenleme_modu_fis"]
                                st.rerun()

                ceki_df = pd.DataFrame({
                    "Barkod": detay["barkod_str"].replace("", "-"),
                    "Kalite Adı": detay["kalite_ad"],
                    "Renk No": detay["renk_no"],
                    "Renk Adı": detay["renk_adi"],
                    "Metre (mt)": detay["metre_num"],
                    "Kilo (kg)": detay["kg_num"]
                })
                st.dataframe(ceki_df, use_container_width=True, hide_index=True)

                st.markdown("#### Kumaş Toplamı")
                ozet_grup = ceki_df.groupby("Kalite Adı", as_index=False).agg(Top=("Metre (mt)", "count"), Toplam_Mt=("Metre (mt)", "sum"), Toplam_Kg=("Kilo (kg)", "sum"))
                for _, g in ozet_grup.iterrows():
                    st.write(f"• **{g['Kalite Adı']}:** {int(g['Top'])} Top | **{float(g['Toplam_Mt']):.2f} mt** | {float(g['Toplam_Kg']):.2f} kg")

                kagit_secimi = st.radio("PDF Sayfa Boyutu", ["A5", "A4 (Yedek)"], horizontal=True, key="pdf_kagit_boyutu")
                secili_format = "A4" if kagit_secimi.startswith("A4") else "A5"

                pdf_bytes = pdf_olustur(ceki_df, sec_fis_no, firma_adi_secili, tarih_secili, format_tipi=secili_format)
                guvenli_firma = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma_adi_secili]).strip()
                dosya_adi_pdf = f"Ceki_Listesi_{sec_fis_no}_{guvenli_firma}.pdf"

                st.markdown("#### Çeki Listesi İşlemleri")
                r1c1, r1c2 = st.columns(2)
                with r1c1: pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi_pdf, f"prev_{sec_fis_no}_{secili_format}")
                with r1c2:
                    if st.button("💾 Kaydet", use_container_width=True, key="btn_kaydet"):
                        try:
                            pdf_drive_kaydet(pdf_bytes, dosya_adi_pdf)
                            st.session_state["kayit_sonucu"] = f"✅ Google Drive → **Haccar_Ceki_Listeleri/{dosya_adi_pdf}** olarak kaydedildi!"
                        except Exception as e:
                            st.session_state["kayit_sonucu"] = f"⚠️ Drive kayıt hatası: {e}"

                r2c1, r2c2 = st.columns(2)
                with r2c1: st.download_button("📥 PDF İndir", pdf_bytes, dosya_adi_pdf, "application/pdf", type="primary", use_container_width=True, key="btn_indir")
                with r2c2: whatsapp_pdf_gonder_butonu_ciz(pdf_bytes, dosya_adi_pdf, firma_adi_secili, musteri_tel_secili, "📲 WhatsApp", f"ceki_{sec_fis_no}_{secili_format}")

                st.markdown("#### ✉️ Nakliyeci / Ambar Zarfı")
                ceki_ambar_adi = st.text_input("Ambar / Nakliyeci Adı (Zorunlu) *", placeholder="Örn: Bursa Anadolu Ambarı...", key=f"ceki_ambar_{sec_fis_no}")
                ceki_zarf_adres = st.text_area("Zarf Alıcı Adresi (Sağ Orta)", value=musteri_adres_secili, height=68, placeholder="Müşteri açık adresi...", key=f"ceki_zarf_adres_{sec_fis_no}")
                ceki_zarf_tel_ekle = st.checkbox("📞 Zarf üzerine telefon numarasını ekle", value=False, key=f"ceki_zarf_tel_ekle_{sec_fis_no}")

                if not ceki_ambar_adi.strip():
                    st.warning("⚠️ Zarf yazdırmak için **Ambar / Nakliyeci Adı** alanını doldurmanız zorunludur.")
                    st.button("✉️ Zarf Yazdır (Ambar Adı Girin)", disabled=True, use_container_width=True, key=f"btn_ceki_zarf_pasif_{sec_fis_no}")
                else:
                    zarf_pdf_ceki = pdf_zarf_olustur(ceki_ambar_adi.strip(), firma_adi_secili, ceki_zarf_adres, musteri_tel_secili, int(len(ceki_df)), telefon_ekle=ceki_zarf_tel_ekle)
                    zarf_dosya_ceki = f"Zarf_{sec_fis_no}_{guvenli_firma}.pdf"
                    zarf_yazdir_butonu_ciz(zarf_pdf_ceki, zarf_dosya_ceki, "✉️ Zarf Yazdır", f"ceki_zarf_{sec_fis_no}")

                if musteri_tel_secili:
                    st.caption(f"📞 Müşteri Telefon / WhatsApp No: **{musteri_tel_secili}**")
                if "kayit_sonucu" in st.session_state:
                    st.info(st.session_state["kayit_sonucu"])
                    del st.session_state["kayit_sonucu"]

# === SEKME 5: RENK EŞLEŞTİRME ===
elif aktif_sekme == SEKMELER[4]:
    st.subheader("🔗 Boyahane → Kartela Renk Eşleştirme Havuzu")
    st.dataframe(df_eslestirme, use_container_width=True, hide_index=True)

# === SEKME 6: ÖZET, KARTELA, MÜŞTERİLER & KULLANICI YÖNETİMİ ===
elif aktif_sekme == SEKMELER[5]:
    c1, c2 = st.columns([1, 2])
    with c1:
        st.subheader("Yeni Kartela Kartı")
        r_no = st.text_input("Renk No (Benzersiz)")
        k_ad = st.text_input("Kalite Adı")
        r_ad = st.text_input("Renk Açıklaması")
        k_foto = st.file_uploader("Kartela Fotoğrafı (Müşteri Kataloğu için - Opsiyonel)", type=["jpg", "jpeg", "png", "webp"], key="yeni_kartela_foto")
        if st.button("Kartı Kaydet", type="primary", use_container_width=True):
            if r_no and k_ad:
                if not df_kartela.empty and r_no.strip() in df_kartela["renk_no"].astype(str).values:
                    st.error("Bu Renk No zaten kayıtlı!")
                else:
                    with st.spinner("Kartela kaydediliyor..."):
                        kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                        g_ref = ""
                        if k_foto is not None:
                            g_ref = kartela_gorseli_drive_yukle(k_foto.getvalue(), r_no.strip())
                        ws_kartela.append_row([r_no.strip(), k_ad.strip(), r_ad.strip(), g_ref], value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ {r_no.strip()} - {k_ad.strip()} kartelaya eklendi!"
                    st.rerun()

        if not df_kartela.empty:
            st.markdown("---")
            st.markdown("**🖼️ Mevcut Kartelaya Fotoğraf Yükle / Güncelle**")
            k_secenek_listesi = [
                f"{str(r['renk_no']).strip()} | {str(r['kalite_ad']).strip()} ({str(r['renk_adi']).strip()})" + (" [📷 Yüklü]" if str(r.get("gorsel_url", "")).strip() else "")
                for _, r in df_kartela.iterrows()
            ]
            secili_k_foto_hedef = st.selectbox("Renk Seçin", k_secenek_listesi, key="mevcut_kartela_foto_sec")
            guncel_k_foto = st.file_uploader("Kartela Fotoğrafı Seç", type=["jpg", "jpeg", "png", "webp"], key="mevcut_kartela_foto_dosya")
            if st.button("📤 Fotoğrafı Kartelaya Kaydet", use_container_width=True, key="btn_kartela_foto_guncelle"):
                if guncel_k_foto is None:
                    st.warning("Lütfen önce bir fotoğraf seçin.")
                else:
                    hedef_r_no = secili_k_foto_hedef.split(" | ")[0].strip()
                    with st.spinner("Kartela fotoğrafı Google Drive'a yükleniyor..."):
                        g_ref = kartela_gorseli_drive_yukle(guncel_k_foto.getvalue(), hedef_r_no)
                        kartela_gorsel_kolonu_guncelle(hedef_r_no, g_ref)
                    drive_gorsel_bytes_getir.clear()
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ **{hedef_r_no}** kartela fotoğrafı güncellendi!"
                    st.rerun()

    with c2:
        st.subheader("Anlık Depo Özeti")
        if not df_kartela.empty:
            df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
            if not df_toplar.empty:
                dep = df_toplar[df_toplar["durum"] == "Depoda"].copy()
                dep["renk_no"] = dep["renk_no"].astype(str)
                dep["metre"] = dep["metre"].apply(sayi_temizle)
                dep["kg"] = dep["kg"].apply(sayi_temizle)
                grp = dep.groupby("renk_no", as_index=False).agg(Top=("id", "count"), Metre=("metre", "sum"), Kg=("kg", "sum"))
                stok_ozet = df_kartela[["renk_no", "kalite_ad", "renk_adi"]].merge(grp, on="renk_no", how="left").fillna(0)
            else:
                stok_ozet = df_kartela[["renk_no", "kalite_ad", "renk_adi"]].copy()
                stok_ozet["Top"], stok_ozet["Metre"], stok_ozet["Kg"] = 0, 0.0, 0.0
            stok_ozet["Fotoğraf"] = df_kartela["gorsel_url"].apply(lambda x: "✅ Var" if str(x).strip() else "-") if "gorsel_url" in df_kartela.columns else "-"
            st.dataframe(stok_ozet, use_container_width=True, hide_index=True)

    # --- SADECE ADMİN İÇİN KULLANICI YÖNETİMİ ---
    if ADMIN_MI:
        st.markdown("---")
        st.subheader("🔐 Kullanıcı & Yetki Yönetimi (Admin Paneli)")
        uk1, uk2 = st.columns([1, 1.5])
        with uk1:
            st.markdown("**Yeni Kullanıcı Ekle**")
            yeni_kul_ad = st.text_input("Kullanıcı Adı (Örn: Ahmet, Depo1)", key="yeni_kul_ad")
            yeni_kul_sifre = st.text_input("Şifre", key="yeni_kul_sifre")
            yeni_kul_rol = st.selectbox("Rol / Yetki", ["Personel", "Admin"], key="yeni_kul_rol")
            if st.button("➕ Kullanıcıyı Oluştur", type="primary", use_container_width=True, key="btn_yeni_kul_ekle"):
                ad_temiz = yeni_kul_ad.strip()
                sifre_temiz = yeni_kul_sifre.strip()
                if not ad_temiz or not sifre_temiz:
                    st.error("Kullanıcı adı ve şifre boş bırakılamaz.")
                else:
                    mevcut_kul_adlari = [tr_kucuk(x.strip()) for x in df_kullanicilar["kullanici_adi"].astype(str).tolist()]
                    if tr_kucuk(ad_temiz) in mevcut_kul_adlari:
                        st.error("Bu kullanıcı adı zaten kayıtlı!")
                    else:
                        kolonlari_tamamla(ws_kullanicilar, KULLANICI_KOLONLARI)
                        ws_kullanicilar.append_row([ad_temiz, sifre_temiz, yeni_kul_rol, "Aktif"], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ '{ad_temiz}' ({yeni_kul_rol}) kullanıcısı oluşturuldu!"
                        st.rerun()

        with uk2:
            st.markdown("**Kayıtlı Kullanıcılar & Şifre / Durum Düzenleme**")
            kul_tablo_df = df_kullanicilar[KULLANICI_KOLONLARI].copy()
            for col in KULLANICI_KOLONLARI:
                kul_tablo_df[col] = kul_tablo_df[col].fillna("").astype(str)
            duz_kul = st.data_editor(
                kul_tablo_df,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                column_config={
                    "kullanici_adi": st.column_config.TextColumn("Kullanıcı Adı"),
                    "sifre": st.column_config.TextColumn("Şifre"),
                    "rol": st.column_config.SelectboxColumn("Rol", options=["Admin", "Personel"], default="Personel"),
                    "durum": st.column_config.SelectboxColumn("Durum", options=["Aktif", "Pasif"], default="Aktif"),
                },
                key="kullanici_editor_tablo"
            )
            if st.button("💾 Kullanıcı Değişikliklerini Kaydet", use_container_width=True, key="btn_kul_guncelle"):
                temiz_k = duz_kul[duz_kul["kullanici_adi"].notna() & (duz_kul["kullanici_adi"].astype(str).str.strip() != "")]
                aktif_admin_var = any(
                    (str(r.get("rol", "")).strip() == "Admin") and (str(r.get("durum", "Aktif")).strip() != "Pasif")
                    for _, r in temiz_k.iterrows()
                )
                if not aktif_admin_var:
                    st.error("❌ Sistemde en az 1 aktif Admin kalmalıdır!")
                else:
                    satirlar = [KULLANICI_KOLONLARI] + [
                        [
                            metin_hucre_temizle(r.get("kullanici_adi", "")),
                            metin_hucre_temizle(r.get("sifre", "")),
                            metin_hucre_temizle(r.get("rol", "Personel")) or "Personel",
                            metin_hucre_temizle(r.get("durum", "Aktif")) or "Aktif",
                        ]
                        for _, r in temiz_k.iterrows()
                    ]
                    ws_kullanicilar.clear()
                    ws_kullanicilar.update("A1", satirlar, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = "✅ Kullanıcı ve yetki ayarları güncellendi!"
                    st.rerun()

    st.markdown("---")
    st.subheader("👥 Kayıtlı Müşteri Havuzu (Sevk Adresi, Telefon & Katalog Şifresi)")

    def musteri_havuzu_filtrele(df_kaynak, arama_str):
        if df_kaynak.empty:
            return df_kaynak
        if not arama_str.strip():
            return df_kaynak
        q = tr_kucuk(arama_str.strip())
        maske = pd.Series(False, index=df_kaynak.index)
        for col in ["firma_adi", "telefon", "adres", "il", "ilce", "vergi_no"]:
            if col in df_kaynak.columns:
                maske |= df_kaynak[col].fillna("").astype(str).apply(lambda x: q in tr_kucuk(x))
        return df_kaynak[maske].reset_index(drop=True)

    if ADMIN_MI:
        mc1, mc2 = st.columns([1, 1.5])
        with mc1:
            st.markdown("**Excel Şablonundan Toplu Müşteri Yükle**")
            musteri_dosya = st.file_uploader("Müşteri Excel / CSV dosyasını seçin", type=["xlsx", "xls", "csv"], key="musteri_excel_uploader")
            if st.button("📥 Excel'den Müşterileri İçeri Al", type="primary", use_container_width=True):
                if musteri_dosya is None:
                    st.warning("Lütfen önce bir Excel veya CSV dosyası seçin.")
                else:
                    try:
                        yuklenen_df = pd.read_csv(musteri_dosya, dtype=str, header=None) if musteri_dosya.name.endswith(".csv") else pd.read_excel(musteri_dosya, dtype=str, header=None)
                        ayristirilanlar = musteri_excel_ayristir(yuklenen_df)
                        if not ayristirilanlar:
                            st.warning("Geçerli müşteri satırı bulunamadı.")
                        else:
                            mevcut_sozluk = {metin_hucre_temizle(r.get("firma_adi", "")): {k: metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI} for _, r in df_musteriler.iterrows() if metin_hucre_temizle(r.get("firma_adi", ""))}
                            yeni_s, gunc_s = 0, 0
                            for kayit in ayristirilanlar:
                                f_ad = kayit["firma_adi"]
                                if f_ad in mevcut_sozluk:
                                    for k in MUSTERI_KOLONLARI:
                                        if k not in ("firma_adi", "portal_sifre") and kayit.get(k):
                                            mevcut_sozluk[f_ad][k] = kayit[k]
                                    gunc_s += 1
                                else:
                                    mevcut_sozluk[f_ad] = kayit
                                    yeni_s += 1
                            ws_musteriler.clear()
                            ws_musteriler.update("A1", [MUSTERI_KOLONLARI] + [[v.get(k, "") for k in MUSTERI_KOLONLARI] for v in mevcut_sozluk.values()], value_input_option="USER_ENTERED")
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"✅ {yeni_s} yeni müşteri eklendi, {gunc_s} güncellendi!"
                            st.rerun()
                    except Exception as e:
                        st.error(f"Hata: {e}")

            with st.expander("➕ Tekli Müşteri Ekle"):
                tc1, tc2 = st.columns(2)
                with tc1:
                    tek_firma = st.text_input("Müşteri / Firma Adı", key="tek_firma")
                    tek_eposta = st.text_input("E-posta", key="tek_eposta")
                    tek_il = st.text_input("İl", key="tek_il")
                    tek_vd = st.text_input("Vergi Dairesi", key="tek_vd")
                with tc2:
                    tek_tel = st.text_input("WhatsApp Telefon No", key="tek_tel")
                    tek_adres = st.text_input("Adres", key="tek_adres")
                    tek_ilce = st.text_input("İlçe", key="tek_ilce")
                    tek_vn = st.text_input("Vergi Numarası", key="tek_vn")
                if st.button("Müşteriyi Kaydet", key="btn_tek_musteri", use_container_width=True):
                    if not tek_firma.strip():
                        st.error("Müşteri adı boş olamaz.")
                    else:
                        ws_musteriler.append_row([tek_firma.strip(), tek_tel.strip(), tek_eposta.strip(), tek_adres.strip(), tek_il.strip(), tek_ilce.strip(), tek_vd.strip(), tek_vn.strip(), "", ""], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ {tek_firma.strip()} eklendi!"
                        st.rerun()

        with mc2:
            st.markdown(f"**Kayıtlı Müşteri Havuzu ({len(df_musteriler)} Cari)**")
            musteri_arama = st.text_input("🔍 Müşteri Ara (Firma adı, telefon, adres, il, ilçe)", placeholder="Örn: İpekyol, Merter, 0532...", key="musteri_havuzu_arama")
            if not df_musteriler.empty:
                gosterim_k = ["firma_adi", "telefon", "portal_sifre", "eposta", "il", "ilce", "vergi_dairesi", "vergi_no", "adres"]
                mus_tam_df = df_musteriler.copy()
                for col in MUSTERI_KOLONLARI:
                    if col not in mus_tam_df.columns:
                        mus_tam_df[col] = ""
                    mus_tam_df[col] = mus_tam_df[col].fillna("").astype(str)
                mus_tam_df = mus_tam_df[gosterim_k]

                filtreli_mus = musteri_havuzu_filtrele(mus_tam_df, musteri_arama)
                if musteri_arama.strip():
                    st.caption(f"🔎 Arama sonucu: **{len(filtreli_mus)}** müşteri bulundu (Düzenleme tüm liste modunda yapılır).")
                    st.dataframe(
                        filtreli_mus[["firma_adi", "telefon", "portal_sifre", "adres", "ilce", "il"]],
                        use_container_width=True,
                        hide_index=True,
                        height=340,
                        column_config={
                            "firma_adi": st.column_config.TextColumn("Firma Adı"),
                            "telefon": st.column_config.TextColumn("Telefon"),
                            "portal_sifre": st.column_config.TextColumn("Katalog Şifresi"),
                            "adres": st.column_config.TextColumn("Sevk Adresi"),
                            "ilce": st.column_config.TextColumn("İlçe"),
                            "il": st.column_config.TextColumn("İl"),
                        }
                    )
                else:
                    duz_m = st.data_editor(
                        mus_tam_df,
                        num_rows="dynamic",
                        use_container_width=True,
                        hide_index=True,
                        height=340,
                        column_config={
                            "firma_adi": st.column_config.TextColumn("Firma Adı"),
                            "telefon": st.column_config.TextColumn("Telefon"),
                            "portal_sifre": st.column_config.TextColumn("🔑 Katalog Şifresi"),
                            "eposta": st.column_config.TextColumn("E-posta"),
                            "il": st.column_config.TextColumn("İl"),
                            "ilce": st.column_config.TextColumn("İlçe"),
                            "vergi_dairesi": st.column_config.TextColumn("Vergi Dairesi"),
                            "vergi_no": st.column_config.TextColumn("Vergi No"),
                            "adres": st.column_config.TextColumn("Adres"),
                        },
                        key="musteri_editor_tablo"
                    )
                    if st.button("💾 Müşteri Tablosu Değişikliklerini Kaydet", use_container_width=True, key="btn_musteri_guncelle"):
                        temiz_m = duz_m[duz_m["firma_adi"].notna() & (duz_m["firma_adi"].astype(str).str.strip() != "")]
                        satirlar = [MUSTERI_KOLONLARI] + [[metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI] for _, r in temiz_m.iterrows()]
                        ws_musteriler.clear()
                        ws_musteriler.update("A1", satirlar, value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = "✅ Müşteri bilgileri güncellendi!"
                        st.rerun()
    else:
        st.info("🔒 Toplu müşteri tablosu düzenleme yetkisi Admin hesabındadır; sevkiyat yaparken tanımlı olmayan müşteriyi arama kutusuna adını yazarak ekleyebilirsiniz.")
        musteri_arama_pers = st.text_input("🔍 Müşteri Ara (Firma adı, telefon, adres, il, ilçe)", placeholder="Örn: İpekyol, Merter, 0532...", key="musteri_havuzu_arama_pers")
        if not df_musteriler.empty:
            pers_kolonlar = ["firma_adi", "telefon", "adres", "ilce", "il"]
            pers_df = df_musteriler[pers_kolonlar].copy()
            for col in pers_kolonlar:
                pers_df[col] = pers_df[col].fillna("").astype(str)
            filtreli_pers = musteri_havuzu_filtrele(pers_df, musteri_arama_pers)
            st.caption(f"📋 Gösterilen kayıt: **{len(filtreli_pers)}** / {len(pers_df)} müşteri")
            st.dataframe(
                filtreli_pers,
                use_container_width=True,
                hide_index=True,
                height=380,
                column_config={
                    "firma_adi": st.column_config.TextColumn("Müşteri / Firma Adı"),
                    "telefon": st.column_config.TextColumn("Telefon No"),
                    "adres": st.column_config.TextColumn("Sevk Adresi"),
                    "ilce": st.column_config.TextColumn("İlçe"),
                    "il": st.column_config.TextColumn("İl"),
                }
            )
