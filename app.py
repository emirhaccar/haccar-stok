import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
from datetime import datetime
import io
import json
import os
import re
import time
import base64
import urllib.request
from PIL import Image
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
    /* Custom HTML iframe butonlarının Streamlit butonlarıyla sıfır kayma ile hizalanması */
    div[data-testid="stColumn"] iframe {
        display: block !important;
        margin: 0 !important;
        padding: 0 !important;
    }
    div[data-testid="stElementContainer"]:has(iframe) {
        margin-bottom: 0 !important;
    }
    /* Sol menü öğelerini dokunmatik dostu yap */
    section[data-testid="stSidebar"] div[role="radiogroup"] label {
        padding: 10px 12px !important;
        border-radius: 8px !important;
        margin-bottom: 4px !important;
        font-size: 15px !important;
        font-weight: 500 !important;
    }
    /* Mobilde yalnızca 2'li buton satırlarının ekrana tam %48-%48 sığmasını sağla (input satırlarını ezme) */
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

# --- 1. ŞİFRELİ GİRİŞ ---
def sifre_kontrol():
    if "giris_yapildi" not in st.session_state:
        st.session_state["giris_yapildi"] = False
    if not st.session_state["giris_yapildi"]:
        st.title("🔒 Stok & Sevkiyat Sistemi")
        c1, _ = st.columns([1, 2])
        with c1:
            sifre = st.text_input("Erişim Şifresi", type="password")
            if st.button("Giriş Yap", type="primary"):
                if sifre == st.secrets["APP_PASSWORD"]:
                    st.session_state["giris_yapildi"] = True
                    st.rerun()
                else:
                    st.error("Hatalı şifre!")
        st.stop()

sifre_kontrol()

# --- 2. GOOGLE SHEETS & DRIVE BAĞLANTISI ---
@st.cache_resource
def baglan_google():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    client = gspread.authorize(creds)
    drive_service = build("drive", "v3", credentials=creds)
    return client.open("Isletme_Stok_DB"), drive_service

sh, drive_service = baglan_google()
ws_kartela = sh.worksheet("kartela")
ws_eslestirme = sh.worksheet("eslestirme")
ws_toplar = sh.worksheet("toplar")
ws_sevkiyat = sh.worksheet("sevkiyatlar")

MUSTERI_KOLONLARI = ["firma_adi", "telefon", "eposta", "adres", "il", "ilce", "vergi_dairesi", "vergi_no", "not"]
TOPLAR_KOLONLARI = ["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum", "barkod"]

@st.cache_resource
def musteriler_sayfasi_getir():
    try:
        ws = sh.worksheet("musteriler")
        basliklar = ws.row_values(1)
        if not basliklar:
            ws.append_row(MUSTERI_KOLONLARI, value_input_option="USER_ENTERED")
        else:
            eksikler = [k for k in MUSTERI_KOLONLARI if k not in basliklar]
            if eksikler:
                if ws.col_count < len(basliklar) + len(eksikler):
                    ws.resize(cols=len(basliklar) + len(eksikler))
                for idx, k in enumerate(eksikler, start=len(basliklar) + 1):
                    ws.update_cell(1, idx, k)
        return ws
    except Exception:
        ws = sh.add_worksheet(title="musteriler", rows=1000, cols=len(MUSTERI_KOLONLARI))
        ws.append_row(MUSTERI_KOLONLARI, value_input_option="USER_ENTERED")
        return ws

ws_musteriler = musteriler_sayfasi_getir()

def toplar_baslik_kontrol():
    basliklar = ws_toplar.row_values(1)
    if not basliklar:
        ws_toplar.append_row(TOPLAR_KOLONLARI, value_input_option="USER_ENTERED")
    elif "barkod" not in basliklar:
        if ws_toplar.col_count < len(basliklar) + 1:
            ws_toplar.resize(cols=len(basliklar) + 1)
        ws_toplar.update_cell(1, len(basliklar) + 1, "barkod")

def sevkiyat_baslik_kontrol():
    basliklar = ws_sevkiyat.row_values(1)
    if basliklar and "top_id" not in basliklar:
        ws_sevkiyat.update_cell(1, len(basliklar) + 1, "top_id")

def pdf_drive_kaydet(pdf_bytes, dosya_adi):
    klasor_adi = "Haccar_Ceki_Listeleri"
    sorgu = f"name='{klasor_adi}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    sonuc = drive_service.files().list(q=sorgu, spaces="drive", fields="files(id, name)").execute()
    klasorler = sonuc.get("files", [])

    if klasorler:
        klasor_id = klasorler[0]["id"]
    else:
        klasor_meta = {"name": klasor_adi, "mimeType": "application/vnd.google-apps.folder"}
        yeni_klasor = drive_service.files().create(body=klasor_meta, fields="id").execute()
        klasor_id = yeni_klasor.get("id")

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

@st.cache_data(ttl=30, show_spinner=False)
def tum_verileri_yukle():
    sayfalar = {
        "kartela": (ws_kartela, ["renk_no", "kalite_ad", "renk_adi"]),
        "eslestirme": (ws_eslestirme, ["boyahane", "boyahane_kodu", "renk_no"]),
        "toplar": (ws_toplar, TOPLAR_KOLONLARI),
        "sevkiyat": (ws_sevkiyat, ["id", "fis_no", "tarih", "firma", "renk_no", "metre", "kg", "top_id"]),
        "musteriler": (ws_musteriler, MUSTERI_KOLONLARI),
    }
    sonuc = {}
    for ad, (ws, kolonlar) in sayfalar.items():
        for deneme in range(3):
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
                if deneme == 2:
                    raise e
                time.sleep(2.5)
    return sonuc

def onbellegi_temizle():
    tum_verileri_yukle.clear()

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
    s = metin_hucre_temizle(val)
    return s.replace(" ", "").upper()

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

def ocr_sayi_duzelt(val, max_makul=250.0):
    num = sayi_temizle(val)
    if num >= max_makul:
        num = round(num / 100.0, 2)
    return num

def musteri_secici_bileseni(df_musteriler, df_sevkiyat, key_prefix, etiket="Müşteri / Firma Seçin", varsayilan_firma=""):
    kayitli = df_musteriler["firma_adi"].dropna().astype(str).str.strip().tolist() if not df_musteriler.empty else []
    gecmis = df_sevkiyat["firma"].dropna().astype(str).str.strip().tolist() if not df_sevkiyat.empty else []
    tum_firmalar = sorted(list({f for f in (kayitli + gecmis) if f != ""}))

    secenekler = [""] + tum_firmalar + ["➕ Yeni Müşteri Yaz..."]
    baslangic_idx = secenekler.index(varsayilan_firma) if varsayilan_firma in secenekler else 0

    secim = st.selectbox(
        etiket,
        options=secenekler,
        index=baslangic_idx,
        placeholder="Müşteri adının ilk 2 harfini yazın...",
        key=f"{key_prefix}_select"
    )
    if secim == "➕ Yeni Müşteri Yaz...":
        yc1, yc2 = st.columns(2)
        with yc1:
            yeni_ad = st.text_input("Yeni Müşteri / Firma Adı", key=f"{key_prefix}_yeni").strip()
        with yc2:
            yeni_tel = st.text_input("WhatsApp Telefon No (Örn: 0532 123 45 67)", key=f"{key_prefix}_yeni_tel").strip()
        return yeni_ad, True, yeni_tel
    mevcut_tel = musteri_telefon_bul(df_musteriler, secim)
    return secim.strip(), False, mevcut_tel

# --- CANLI KAMERA İLE BARKOD OKUYUCU BİLEŞENİ ---
def kamera_barkod_tarayici_ciz():
    """
    Telefon arka kamerasını açarak BarcodeDetector API ile barkod okur
    ve okunan barkod kodunu otomatik olarak sayfadaki barkod giriş kutusuna aktarır.
    """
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
        #btnBaslat {
            background-color: #0d6efd;
        }
        #btnDurdur {
            background-color: #dc3545;
            display: none;
        }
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
            max-height: 230px;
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

        const nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, "value").set;
        nativeInputValueSetter.call(input, kod);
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

    async function kamerayiDurdur() {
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
                if (taramaAktif) {
                    requestAnimationFrame(tara);
                }
            };
            requestAnimationFrame(tara);
        } catch (err) {
            durumMetni.innerText = "❌ Kamera izni verilmedi veya açılamadı: " + err.message;
        }
    });
    </script>
    </body>
    </html>
    """
    components.html(html_kod, height=295)

# --- 3. SADE TASARIMLI, RENK ARA TOPLAMLI & SABİT LOGOLU PDF OLUŞTURUCU ---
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

def sabit_logo_stream_getir():
    uygulama_dizini = os.path.dirname(os.path.abspath(__file__))
    aranacak_dizinler = [uygulama_dizini, os.getcwd(), "."]
    aday_isimler = ["logo.jpg", "logo.png", "logo.jpeg", "LOGO.jpg", "LOGO.png", "LOGO.jpeg"]

    bulunan_yol = None
    for dizin in aranacak_dizinler:
        if not os.path.isdir(dizin):
            continue
        mevcut_dosyalar = os.listdir(dizin)
        for aday in aday_isimler:
            if aday in mevcut_dosyalar:
                bulunan_yol = os.path.join(dizin, aday)
                break
        if bulunan_yol:
            break
        for f_name in mevcut_dosyalar:
            if f_name.lower().startswith("logo.") and f_name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                bulunan_yol = os.path.join(dizin, f_name)
                break
        if bulunan_yol:
            break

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

def sigan_hucre_yaz(pdf, font_adi, genislik, yukseklik, metin, hiza="L", border=0, baz_boyut=6.8, min_boyut=3.5, stil="", fill=False):
    s = str(metin)
    boyut = baz_boyut
    pdf.set_font(font_adi, stil, boyut)
    hedef_genislik = genislik - 0.8
    while boyut > min_boyut and pdf.get_string_width(s) > hedef_genislik:
        boyut -= 0.25
        pdf.set_font(font_adi, stil, boyut)
    pdf.cell(genislik, yukseklik, s, border=border, align=hiza, fill=fill)

def pdf_olustur(kalemler_df, fis_no, firma, tarih):
    font_path = font_hazirla()
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    def antet_ciz():
        logo_buf = sabit_logo_stream_getir()
        if logo_buf is not None:
            pdf.image(logo_buf, x=6, y=6, w=45)
        else:
            pdf.set_xy(6, 9)
            pdf.set_font(font_adi, "B", 13)
            pdf.cell(90, 7, tr_temizle("HACCAR TEKSTİL"), ln=False, align="L")

        pdf.set_xy(110, 7)
        pdf.set_font(font_adi, "B", 13)
        pdf.cell(94, 6, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")
        pdf.set_x(110)
        pdf.set_font(font_adi, "", 8.5)
        pdf.cell(94, 5, tr_temizle(f"Fiş No: {fis_no}   |   Tarih: {tarih}"), ln=True, align="R")

        pdf.set_draw_color(180, 180, 180)
        pdf.set_xy(6, 26)
        pdf.set_font(font_adi, "B", 9.5)
        pdf.cell(198, 6.5, tr_temizle(f"Müşteri / Firma: {firma}"), border="B", ln=True)

    antet_ciz()

    blok_x_koordinatlari = [6.0, 74.0, 142.0]
    kolon_genislikleri = [5.5, 16.5, 20.0, 10.5, 9.5]
    kolon_basliklari = ["No", "Kalite", "Renk", "Mt", "Kg"]
    kolon_hizalari = ["C", "L", "L", "R", "R"]
    satir_yuksekligi = 5.7
    baslik_yuksekligi = 6.2
    blok_satir_kapasitesi = 25

    def blok_basligi_ciz(x_pos, y_pos):
        pdf.set_xy(x_pos, y_pos)
        pdf.set_draw_color(120, 120, 120)
        pdf.set_font(font_adi, "B", 6.8)
        for i in range(5):
            pdf.cell(kolon_genislikleri[i], baslik_yuksekligi, tr_temizle(kolon_basliklari[i]), border="TB", align=kolon_hizalari[i])

    calisma_df = kalemler_df.copy()
    calisma_df["_kalite"] = calisma_df["Kalite Adı"].astype(str).str.strip()
    calisma_df["_renk_no"] = calisma_df["Renk No"].astype(str).str.strip()
    calisma_df["_renk_adi"] = calisma_df["Renk Adı"].astype(str).str.strip() if "Renk Adı" in calisma_df.columns else ""
    calisma_df["_mt"] = pd.to_numeric(calisma_df["Metre (mt)"], errors="coerce").fillna(0.0)
    calisma_df["_kg"] = pd.to_numeric(calisma_df["Kilo (kg)"], errors="coerce").fillna(0.0)

    kayitlar = []
    global_top_sayaci = 0

    for (kalite_grp, renk_no_grp, renk_adi_grp), grp in calisma_df.groupby(["_kalite", "_renk_no", "_renk_adi"], sort=False):
        renk_tam = f"{renk_no_grp} {renk_adi_grp}".strip() if renk_adi_grp else renk_no_grp
        for _, row in grp.iterrows():
            global_top_sayaci += 1
            kayitlar.append({
                "tip": "top",
                "degerler": (
                    str(global_top_sayaci),
                    kalite_grp,
                    renk_tam,
                    f"{row['_mt']:.2f}",
                    f"{row['_kg']:.2f}"
                )
            })
        renk_top_adedi = len(grp)
        renk_toplam_mt = grp["_mt"].sum()
        renk_toplam_kg = grp["_kg"].sum()
        kayitlar.append({
            "tip": "ara_toplam",
            "etiket": f"{renk_top_adedi} Top Top.",
            "mt": f"{renk_toplam_mt:.2f}",
            "kg": f"{renk_toplam_kg:.2f}"
        })

    toplam_top = global_top_sayaci
    toplam_satir_adedi = len(kayitlar)
    sayfa_basi_kapasite = blok_satir_kapasitesi * 3
    tablo_ust_y = 35.0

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
            if satir_no + 1 > max_satir_bu_sayfada:
                max_satir_bu_sayfada = satir_no + 1

            x_cur = blok_x_koordinatlari[blok_no]
            y_cur = tablo_ust_y + baslik_yuksekligi + (satir_no * satir_yuksekligi)

            pdf.set_xy(x_cur, y_cur)
            if item["tip"] == "top":
                pdf.set_draw_color(228, 228, 228)
                for k_idx in range(5):
                    hucre_metni = tr_temizle(item["degerler"][k_idx])
                    sigan_hucre_yaz(
                        pdf,
                        font_adi=font_adi,
                        genislik=kolon_genislikleri[k_idx],
                        yukseklik=satir_yuksekligi,
                        metin=hucre_metni,
                        hiza=kolon_hizalari[k_idx],
                        border="B",
                        baz_boyut=6.6,
                        min_boyut=3.5,
                        stil="",
                        fill=False
                    )
            else:
                pdf.set_fill_color(242, 243, 245)
                pdf.set_draw_color(145, 145, 145)
                sol_birlesik_genislik = kolon_genislikleri[0] + kolon_genislikleri[1] + kolon_genislikleri[2]
                sigan_hucre_yaz(
                    pdf,
                    font_adi=font_adi,
                    genislik=sol_birlesik_genislik,
                    yukseklik=satir_yuksekligi,
                    metin=tr_temizle(item["etiket"]),
                    hiza="R",
                    border="TB",
                    baz_boyut=6.5,
                    min_boyut=4.0,
                    stil="B",
                    fill=True
                )
                sigan_hucre_yaz(
                    pdf,
                    font_adi=font_adi,
                    genislik=kolon_genislikleri[3],
                    yukseklik=satir_yuksekligi,
                    metin=tr_temizle(item["mt"]),
                    hiza="R",
                    border="TB",
                    baz_boyut=6.5,
                    min_boyut=4.0,
                    stil="B",
                    fill=True
                )
                sigan_hucre_yaz(
                    pdf,
                    font_adi=font_adi,
                    genislik=kolon_genislikleri[4],
                    yukseklik=satir_yuksekligi,
                    metin=tr_temizle(item["kg"]),
                    hiza="R",
                    border="TB",
                    baz_boyut=6.5,
                    min_boyut=4.0,
                    stil="B",
                    fill=True
                )

        son_y = tablo_ust_y + baslik_yuksekligi + (max_satir_bu_sayfada * satir_yuksekligi) + 5

    grup = kalemler_df.groupby("Kalite Adı", as_index=False).agg(
        Top_Sayisi=("Metre (mt)", "count"),
        Toplam_Mt=("Metre (mt)", "sum"),
        Toplam_Kg=("Kilo (kg)", "sum")
    )
    gereken_yukseklik = 16 + (len(grup) * 5.5)
    if son_y + gereken_yukseklik > 289:
        pdf.add_page()
        antet_ciz()
        son_y = 36

    pdf.set_draw_color(140, 140, 140)
    pdf.set_xy(6, son_y)
    pdf.set_font(font_adi, "B", 9)
    pdf.cell(198, 6, tr_temizle("Kumaş Toplamı"), ln=True)
    pdf.set_font(font_adi, "", 8.5)

    for _, g in grup.iterrows():
        pdf.set_x(6)
        satir_metni = f"• {g['Kalite Adı']}:  {int(g['Top_Sayisi'])} Top  |  {g['Toplam_Mt']:.2f} mt  |  {g['Toplam_Kg']:.2f} kg"
        pdf.cell(198, 5.2, tr_temizle(satir_metni), ln=True)

    pdf.ln(1.5)
    pdf.set_x(6)
    pdf.set_font(font_adi, "B", 10)
    genel_mt = kalemler_df["Metre (mt)"].sum()
    genel_kg = kalemler_df["Kilo (kg)"].sum()
    pdf.cell(198, 7.5, tr_temizle(f"GENEL TOPLAM:  {toplam_top} Top  |  {genel_mt:.2f} mt  |  {genel_kg:.2f} kg"), border="T", ln=True, align="R")

    return bytes(pdf.output())

def pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi, key_suffix="prev"):
    """Tek dokunuşla yeni sekmede doğrudan PDF açar."""
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        html, body {{
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            overflow: hidden;
            background: transparent;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }}
        button {{
            width: 100%;
            height: 44px;
            background-color: #ffffff;
            color: #31333F;
            border: 1px solid rgba(49, 51, 63, 0.2);
            border-radius: 8px;
            font-size: 14px;
            font-weight: 400;
            cursor: pointer;
            white-space: nowrap;
            display: flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
        }}
        button:hover {{
            border-color: #ff4b4b;
            color: #ff4b4b;
        }}
    </style>
    </head>
    <body>
    <button id="prevBtn_{key_suffix}">👁️ Ön İzleme</button>
    <script>
    document.getElementById('prevBtn_{key_suffix}').addEventListener('click', () => {{
        const byteChars = atob('{b64_pdf}');
        const byteNumbers = new Array(byteChars.length);
        for (let i = 0; i < byteChars.length; i++) {{
            byteNumbers[i] = byteChars.charCodeAt(i);
        }}
        const byteArray = new Uint8Array(byteNumbers);
        const blob = new Blob([byteArray], {{ type: 'application/pdf' }});
        const blobUrl = URL.createObjectURL(blob);
        const yeniSekme = window.open(blobUrl, '_blank');
        if (!yeniSekme) {{
            const a = document.createElement('a');
            a.href = blobUrl;
            a.target = '_blank';
            a.download = {guvenli_dosya};
            a.click();
        }}
    }});
    </script>
    </body>
    </html>
    """
    components.html(html_kod, height=44)

def whatsapp_pdf_gonder_butonu_ciz(pdf_bytes, dosya_adi, firma_adi, telefon_raw, buton_etiketi="📲 WhatsApp", key_suffix="wa"):
    """
    Mobilde gerçek PDF dosyasını (navigator.share) doğrudan WhatsApp'a ekler.
    Masaüstünde PDF'i indirir ve müşterinin WhatsApp Web sohbetini açar.
    """
    wa_numara = telefon_whatsapp_formatla(telefon_raw)
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    guvenli_baslik = json.dumps(f"Çeki Listesi - {firma_adi}")
    wa_chat_url = f"https://wa.me/{wa_numara}" if wa_numara else "https://web.whatsapp.com/"

    html_kod = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        html, body {{
            margin: 0;
            padding: 0;
            width: 100%;
            height: 100%;
            overflow: hidden;
            background: transparent;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }}
        button {{
            width: 100%;
            height: 44px;
            background-color: #25D366;
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            white-space: nowrap;
            display: flex;
            align-items: center;
            justify-content: center;
            box-sizing: border-box;
        }}
        button:hover {{
            background-color: #20bd5a;
        }}
    </style>
    </head>
    <body>
    <button id="waBtn_{key_suffix}">{buton_etiketi}</button>
    <script>
    document.getElementById('waBtn_{key_suffix}').addEventListener('click', async () => {{
        const byteChars = atob('{b64_pdf}');
        const byteNumbers = new Array(byteChars.length);
        for (let i = 0; i < byteChars.length; i++) {{
            byteNumbers[i] = byteChars.charCodeAt(i);
        }}
        const byteArray = new Uint8Array(byteNumbers);
        const file = new File([byteArray], {guvenli_dosya}, {{ type: 'application/pdf' }});

        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{
                await navigator.share({{
                    title: {guvenli_baslik},
                    files: [file]
                }});
                return;
            }} catch (err) {{
                if (err.name === 'AbortError') return;
            }}
        }}

        const blobUrl = URL.createObjectURL(file);
        const a = document.createElement('a');
        a.href = blobUrl;
        a.download = {guvenli_dosya};
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.open('{wa_chat_url}', '_blank');
    }});
    </script>
    </body>
    </html>
    """
    components.html(html_kod, height=44)

def ceki_listesi_iptal_ve_stoga_iade(hedef_fis_no):
    tum_svk = ws_sevkiyat.get_all_values()
    if len(tum_svk) <= 1:
        return 0

    svk_baslik = tum_svk[0]
    fis_kolon_idx = svk_baslik.index("fis_no") if "fis_no" in svk_baslik else 1
    renk_kolon_idx = svk_baslik.index("renk_no") if "renk_no" in svk_baslik else 4
    mt_kolon_idx = svk_baslik.index("metre") if "metre" in svk_baslik else 5
    kg_kolon_idx = svk_baslik.index("kg") if "kg" in svk_baslik else 6
    top_id_kolon_idx = svk_baslik.index("top_id") if "top_id" in svk_baslik else -1

    silinecek_svk_satirlari = []
    kalan_svk_satirlari = [svk_baslik]

    for row in tum_svk[1:]:
        if len(row) > fis_kolon_idx and str(row[fis_kolon_idx]).strip() == str(hedef_fis_no).strip():
            silinecek_svk_satirlari.append(row)
        else:
            kalan_svk_satirlari.append(row)

    if not silinecek_svk_satirlari:
        return 0

    tum_toplar = ws_toplar.get_all_values()
    iade_edilen_top_sayisi = 0

    if len(tum_toplar) > 1:
        top_baslik = tum_toplar[0]
        top_satirlar = [
            r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)]
            for r in tum_toplar[1:]
        ]

        for svk_r in silinecek_svk_satirlari:
            hedef_top_id = str(svk_r[top_id_kolon_idx]).strip() if (top_id_kolon_idx != -1 and len(svk_r) > top_id_kolon_idx) else ""
            svk_renk = str(svk_r[renk_kolon_idx]).strip() if len(svk_r) > renk_kolon_idx else ""
            svk_mt = sayi_temizle(svk_r[mt_kolon_idx]) if len(svk_r) > mt_kolon_idx else 0.0
            svk_kg = sayi_temizle(svk_r[kg_kolon_idx]) if len(svk_r) > kg_kolon_idx else 0.0

            eslesti = False
            if hedef_top_id:
                for t_r in top_satirlar:
                    if str(t_r[0]).strip() == hedef_top_id:
                        if str(t_r[6]).strip() == "Depoda":
                            yeni_mt = round(sayi_temizle(t_r[4]) + svk_mt, 2)
                            yeni_kg = round(sayi_temizle(t_r[5]) + svk_kg, 2)
                            t_r[4] = tr_sayi_yaz(yeni_mt)
                            t_r[5] = tr_sayi_yaz(yeni_kg)
                        else:
                            t_r[6] = "Depoda"
                        eslesti = True
                        iade_edilen_top_sayisi += 1
                        break

            if not eslesti:
                for t_r in top_satirlar:
                    if (
                        str(t_r[6]).strip() == "Sevk Edildi"
                        and str(t_r[1]).strip() == svk_renk
                        and abs(sayi_temizle(t_r[4]) - svk_mt) < 0.02
                        and abs(sayi_temizle(t_r[5]) - svk_kg) < 0.02
                    ):
                        t_r[6] = "Depoda"
                        eslesti = True
                        iade_edilen_top_sayisi += 1
                        break

            if not eslesti and svk_mt > 0:
                mevcut_idler = [int(r[0]) for r in top_satirlar if str(r[0]).strip().isdigit()]
                yeni_id = (max(mevcut_idler) + 1) if mevcut_idler else 1
                yeni_satir = [
                    str(yeni_id),
                    svk_renk,
                    "İade / İptal",
                    "-",
                    tr_sayi_yaz(svk_mt),
                    tr_sayi_yaz(svk_kg),
                    "Depoda"
                ]
                if len(top_baslik) >= 8:
                    yeni_satir.append("")
                top_satirlar.append(yeni_satir)
                iade_edilen_top_sayisi += 1

        ws_toplar.clear()
        ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")

    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", kalan_svk_satirlari, value_input_option="USER_ENTERED")
    return iade_edilen_top_sayisi

def ceki_listesi_guncelle(eski_fis_no, yeni_fis_no, yeni_firma, yeni_tarih, guncel_satirlar_df, eklenecek_yeni_top_idler):
    sevkiyat_baslik_kontrol()
    tum_svk = ws_sevkiyat.get_all_values()
    svk_baslik = tum_svk[0] if tum_svk else ["id", "fis_no", "tarih", "firma", "renk_no", "metre", "kg", "top_id"]
    if "top_id" not in svk_baslik:
        svk_baslik.append("top_id")

    fis_idx = svk_baslik.index("fis_no")
    renk_idx = svk_baslik.index("renk_no")
    mt_idx = svk_baslik.index("metre")
    kg_idx = svk_baslik.index("kg")
    top_id_idx = svk_baslik.index("top_id")

    eski_svk_satirlari = {}
    diger_svk_satirlari = []
    max_svk_id = 0

    for r in tum_svk[1:]:
        r_tam = r + [""] * (len(svk_baslik) - len(r))
        if str(r_tam[0]).strip().isdigit():
            max_svk_id = max(max_svk_id, int(str(r_tam[0]).strip()))
        if str(r_tam[fis_idx]).strip() == str(eski_fis_no).strip():
            eski_svk_satirlari[str(r_tam[0]).strip()] = r_tam
        else:
            diger_svk_satirlari.append(r_tam)

    tum_toplar = ws_toplar.get_all_values()
    top_baslik = tum_toplar[0]
    top_satirlar = [
        r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)]
        for r in tum_toplar[1:]
    ]

    korunan_svk_idler = set()
    yeni_bu_fis_satirlari = []

    for _, row in guncel_satirlar_df.iterrows():
        svk_id_str = str(row["svk_id"]).strip()
        renk_val = str(row["Renk No"]).strip()
        mt_val = sayi_temizle(row["Metre (mt)"])
        kg_val = sayi_temizle(row["Kilo (kg)"])
        top_id_str = str(row.get("top_id", "")).strip()

        if mt_val <= 0:
            continue

        korunan_svk_idler.add(svk_id_str)
        yeni_bu_fis_satirlari.append([
            svk_id_str,
            yeni_fis_no.strip(),
            yeni_tarih.strip(),
            yeni_firma.strip(),
            renk_val,
            tr_sayi_yaz(mt_val),
            tr_sayi_yaz(kg_val),
            top_id_str
        ])

        if top_id_str:
            for t_r in top_satirlar:
                if str(t_r[0]).strip() == top_id_str and str(t_r[6]).strip() == "Sevk Edildi":
                    t_r[1] = renk_val
                    t_r[4] = tr_sayi_yaz(mt_val)
                    t_r[5] = tr_sayi_yaz(kg_val)
                    break

    iade_sayisi = 0
    for eski_id, eski_r in eski_svk_satirlari.items():
        if eski_id not in korunan_svk_idler:
            hedef_top_id = str(eski_r[top_id_idx]).strip()
            svk_renk = str(eski_r[renk_idx]).strip()
            svk_mt = sayi_temizle(eski_r[mt_idx])
            svk_kg = sayi_temizle(eski_r[kg_idx])

            eslesti = False
            if hedef_top_id:
                for t_r in top_satirlar:
                    if str(t_r[0]).strip() == hedef_top_id:
                        if str(t_r[6]).strip() == "Depoda":
                            t_r[4] = tr_sayi_yaz(sayi_temizle(t_r[4]) + svk_mt)
                            t_r[5] = tr_sayi_yaz(sayi_temizle(t_r[5]) + svk_kg)
                        else:
                            t_r[6] = "Depoda"
                        eslesti = True
                        iade_sayisi += 1
                        break
            if not eslesti:
                for t_r in top_satirlar:
                    if (
                        str(t_r[6]).strip() == "Sevk Edildi"
                        and str(t_r[1]).strip() == svk_renk
                        and abs(sayi_temizle(t_r[4]) - svk_mt) < 0.02
                    ):
                        t_r[6] = "Depoda"
                        eslesti = True
                        iade_sayisi += 1
                        break

    eklenen_sayisi = 0
    if eklenecek_yeni_top_idler:
        hedef_set = {str(x).strip() for x in eklenecek_yeni_top_idler}
        for t_r in top_satirlar:
            t_id_s = str(t_r[0]).strip()
            if t_id_s in hedef_set and str(t_r[6]).strip() == "Depoda":
                t_r[6] = "Sevk Edildi"
                max_svk_id += 1
                eklenen_sayisi += 1
                yeni_bu_fis_satirlari.append([
                    str(max_svk_id),
                    yeni_fis_no.strip(),
                    yeni_tarih.strip(),
                    yeni_firma.strip(),
                    str(t_r[1]).strip(),
                    tr_sayi_yaz(sayi_temizle(t_r[4])),
                    tr_sayi_yaz(sayi_temizle(t_r[5])),
                    t_id_s
                ])

    ws_toplar.clear()
    ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")

    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", [svk_baslik] + diger_svk_satirlari + yeni_bu_fis_satirlari, value_input_option="USER_ENTERED")
    return iade_sayisi, eklenen_sayisi

def musteri_excel_ayristir(yuklenen_df):
    if yuklenen_df.empty:
        return []

    baslik_anahtarlari = {"müşteri ve tedarikçi ismi", "müşteri adı", "firma adı", "ünvan", "unvan"}
    kayitlar = []

    for idx, row in yuklenen_df.iterrows():
        firma_adi = metin_hucre_temizle(row.iloc[0]) if len(row) > 0 else ""
        if not firma_adi:
            continue
        if idx == 0 and tr_kucuk(firma_adi) in baslik_anahtarlari:
            continue

        eposta = metin_hucre_temizle(row.iloc[1]) if len(row) > 1 else ""
        adres = metin_hucre_temizle(row.iloc[2]) if len(row) > 2 else ""
        il = metin_hucre_temizle(row.iloc[3]) if len(row) > 3 else ""
        ilce = metin_hucre_temizle(row.iloc[4]) if len(row) > 4 else ""
        telefon = metin_hucre_temizle(row.iloc[5]) if len(row) > 5 else ""
        vergi_dairesi = metin_hucre_temizle(row.iloc[7]) if len(row) > 7 else ""
        vergi_no = metin_hucre_temizle(row.iloc[8]) if len(row) > 8 else ""

        kayitlar.append({
            "firma_adi": firma_adi,
            "telefon": telefon,
            "eposta": eposta,
            "adres": adres,
            "il": il,
            "ilce": ilce,
            "vergi_dairesi": vergi_dairesi,
            "vergi_no": vergi_no,
            "not": ""
        })
    return kayitlar

# --- 4. GEMINI AI İLE FOTOĞRAFTAN FİŞ OKUMA (BARKOD DESTEKLİ) ---
def fisi_yapay_zeka_ile_oku(image_bytes):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    img = Image.open(io.BytesIO(image_bytes))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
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
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[img, prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json")
    )
    veri = json.loads(resp.text)

    kumas_kontrol = tr_kucuk(veri.get("kumas_cinsi", ""))
    renk_kontrol = tr_kucuk(veri.get("boyahane_renk_kodu", ""))
    boyahane_kontrol = tr_kucuk(veri.get("boyahane", ""))
    if ("abraham" in kumas_kontrol or "petrol" in renk_kontrol or "acarer" in boyahane_kontrol):
        veri["boyahane"] = "Acarer Boyahanesi"

    for t in veri.get("toplar", []):
        t["barkod"] = barkod_temizle(t.get("barkod", ""))
        t["metre"] = ocr_sayi_duzelt(t.get("metre", 0), max_makul=250.0)
        t["kg"] = ocr_sayi_duzelt(t.get("kg", 0), max_makul=120.0)
    return veri

# --- 5. VERİLERİ ÇEK ---
veriler = tum_verileri_yukle()
df_kartela = veriler["kartela"].copy()
df_eslestirme = veriler["eslestirme"].copy()
df_toplar = veriler["toplar"].copy()
df_sevkiyat = veriler["sevkiyat"].copy()
df_musteriler = veriler["musteriler"].copy()

# --- SOLDAN KAYAR MENÜ (SIDEBAR) ---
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

with st.sidebar:
    st.markdown("### 🧵 HACCAR TEKSTİL")
    st.caption("Stok & Sevkiyat Yönetimi")
    st.markdown("---")
    aktif_sekme = st.radio(
        "Sayfalar",
        SEKMELER,
        label_visibility="collapsed",
        key="aktif_sekme",
        on_change=sekme_degisti_otomatik_kapat
    )
    st.markdown("---")
    if not df_toplar.empty:
        dep_sayac = df_toplar[df_toplar["durum"] == "Depoda"]
        dep_mt_ozet = dep_sayac["metre"].apply(sayi_temizle).sum()
        st.caption(f"📦 **Depoda:** {len(dep_sayac)} Top  |  {dep_mt_ozet:,.2f} mt")

if st.session_state.get("sidebar_kapat_tetik", 0) > 0:
    st.session_state["sidebar_kapat_tetik"] = 0
    benzersiz_id = str(time.time())
    components.html(
        f"""
        <!-- {benzersiz_id} -->
        <script>
        (function() {{
            const win = window.parent;
            const doc = win.document;
            if (win.innerWidth <= 992) {{
                const kapat = () => {{
                    const sidebar = doc.querySelector('section[data-testid="stSidebar"]');
                    if (!sidebar || sidebar.getAttribute('aria-expanded') === 'false') return;

                    const btn = doc.querySelector('[data-testid="stSidebarCollapseButton"] button')
                             || doc.querySelector('button[aria-label="Close sidebar"]')
                             || sidebar.querySelector('button[kind="header"]')
                             || sidebar.querySelector('button');
                    if (btn) {{
                        btn.click();
                    }}

                    const backdrop = doc.querySelector('[data-testid="stSidebarUserContent"]')?.parentElement?.previousElementSibling;
                    if (sidebar.getAttribute('aria-expanded') === 'true' && backdrop) {{
                        backdrop.click();
                    }}
                }};
                setTimeout(kapat, 60);
                setTimeout(kapat, 200);
            }}
        }})();
        </script>
        """,
        height=0,
    )

if "basari_mesaji" in st.session_state:
    st.success(st.session_state["basari_mesaji"])
    st.toast(st.session_state["basari_mesaji"], icon="✅")
    del st.session_state["basari_mesaji"]

# Sevkiyat tamamlandıktan hemen sonra çıkan doğrudan PDF WhatsApp gönderim kartı
if "son_sevkiyat_wa" in st.session_state:
    wa_bilgi = st.session_state["son_sevkiyat_wa"]
    with st.container(border=True):
        wc1, wc2 = st.columns([2, 1])
        with wc1:
            st.markdown("#### 📲 Sevkiyat Çeki Listesi PDF'ini Gönder")
            st.write(f"**Fiş No:** {wa_bilgi['fis_no']}  |  **Müşteri:** {wa_bilgi['firma']}  |  **Toplam:** {wa_bilgi['top_sayisi']} Top / {wa_bilgi['toplam_mt']:.2f} mt")
        with wc2:
            whatsapp_pdf_gonder_butonu_ciz(
                pdf_bytes=wa_bilgi["pdf_bytes"],
                dosya_adi=wa_bilgi["dosya_adi"],
                firma_adi=wa_bilgi["firma"],
                telefon_raw=wa_bilgi["telefon"],
                buton_etiketi="📲 WhatsApp PDF",
                key_suffix="yeni_svk"
            )
    del st.session_state["son_sevkiyat_wa"]

# === SEKME 1: BOYAHANE FİŞİ YÜKLE ===
if aktif_sekme == SEKMELER[0]:
    st.subheader("📸 Fotoğraftan Çeki Listesi İçeri Al")
    yuklenen_foto = st.file_uploader("Boyahane çeki listesi fotoğrafını çek veya galeriden seç")
    
    if yuklenen_foto is not None:
        if st.button("🔍 Fotoğrafı Oku ve Tabloya Çıkar", type="primary"):
            with st.spinner("Yapay zeka fişteki barkod, metre ve kiloları okuyor..."):
                st.session_state["okunan_fis"] = fisi_yapay_zeka_ile_oku(yuklenen_foto.getvalue())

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

        secili_renk_no = None
        yeni_k_ad = okunan_kumas
        yeni_r_ad = ""
        if not eslesen.empty:
            secili_renk_no = str(eslesen.iloc[0]["renk_no"])
            st.info(f"✅ Otomatik Eşleşti → Bizim Kartela Renk No: **{secili_renk_no}**")
        else:
            st.warning(f"⚠️ `{b_kod}` kodu sistemde kayıtlı değil. Hangi Kartela Renk No'ya ait olduğunu seçin veya yeni açın:")
            secenek = st.radio("Kartela Seçimi", ["Mevcut Karteladan Seç", "Yeni Kartela Renk No Aç"], horizontal=True)
            if secenek == "Mevcut Karteladan Seç" and not df_kartela.empty:
                liste = df_kartela["renk_no"].astype(str) + " - " + df_kartela["kalite_ad"] + " (" + df_kartela["renk_adi"] + ")"
                secim = st.selectbox("Kartela Seç", liste)
                secili_renk_no = secim.split(" - ")[0]
            else:
                c1, c2, c3 = st.columns(3)
                with c1:
                    yeni_r_no = st.text_input("Bizim Renk No (Örn: 5321)")
                with c2:
                    yeni_k_ad = st.text_input("Kalite Adı", value=okunan_kumas)
                with c3:
                    yeni_r_ad = st.text_input("Renk Adı (Opsiyonel)")
                secili_renk_no = yeni_r_no.strip()

        ham_df = pd.DataFrame(fis.get("toplar", []))
        if "barkod" not in ham_df.columns:
            ham_df["barkod"] = ""
        ham_df = ham_df[["barkod", "metre", "kg"]]

        toplar_edit = st.data_editor(
            ham_df,
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "barkod": st.column_config.TextColumn("Barkod No"),
                "metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", step=0.1),
                "kg": st.column_config.NumberColumn("Kilo (kg)", format="%.2f", step=0.1),
            }
        )
        toplam_mt = pd.to_numeric(toplar_edit["metre"], errors="coerce").fillna(0).sum()
        toplam_kg = pd.to_numeric(toplar_edit["kg"], errors="coerce").fillna(0).sum()
        barkodlu_sayisi = sum(1 for b in toplar_edit["barkod"] if barkod_temizle(b) != "")
        st.write(f"**Toplam:** {len(toplar_edit)} Top ({barkodlu_sayisi} Barkodlu)  |  **{toplam_mt:.2f} mt**  |  **{toplam_kg:.2f} kg**")

        st.markdown("---")
        islem_yonu = st.radio(
            "Bu mallar nereye gidecek?",
            ["📦 Depoya Al", "🚚 Doğrudan Müşteriye Sevk Et (Depoya Girmeden)"],
            horizontal=True
        )

        direkt_firma = ""
        yeni_musteri_mi = False
        direkt_tel = ""
        direkt_fis_no = ""
        if islem_yonu.startswith("🚚"):
            dc1, dc2 = st.columns(2)
            with dc1:
                direkt_firma, yeni_musteri_mi, direkt_tel = musteri_secici_bileseni(
                    df_musteriler, df_sevkiyat, key_prefix="direkt", etiket="Müşteri / Firma Seçin (İlk 2 harfi yazın)"
                )
            with dc2:
                direkt_fis_no = st.text_input("Sevkiyat Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="direkt_fis")

        buton_etiketi = "🚚 Onayla ve Doğrudan Müşteriye Sevk Et" if islem_yonu.startswith("🚚") else "✅ Onayla ve Stoğa Aktar"
        if st.button(buton_etiketi, type="primary", use_container_width=True):
            if not secili_renk_no:
                st.error("Lütfen bir Kartela Renk No belirleyin.")
            elif islem_yonu.startswith("🚚") and not direkt_firma:
                st.error("Doğrudan sevkiyat için Müşteri / Firma seçmeli veya yazmalısınız.")
            else:
                with st.spinner("Google Sheets'e işleniyor..."):
                    toplar_baslik_kontrol()
                    sevkiyat_baslik_kontrol()
                    if df_kartela.empty or secili_renk_no not in df_kartela["renk_no"].astype(str).values:
                        ws_kartela.append_row([secili_renk_no, yeni_k_ad, yeni_r_ad], value_input_option="USER_ENTERED")
                        kalite_adi_pdf = yeni_k_ad
                        renk_adi_pdf = yeni_r_ad
                    else:
                        k_satir = df_kartela[df_kartela["renk_no"].astype(str) == str(secili_renk_no)].iloc[0]
                        kalite_adi_pdf = str(k_satir["kalite_ad"])
                        renk_adi_pdf = str(k_satir["renk_adi"])

                    if eslesen.empty:
                        ws_eslestirme.append_row([b_ad, b_kod, secili_renk_no], value_input_option="USER_ENTERED")
                    if islem_yonu.startswith("🚚") and yeni_musteri_mi and direkt_firma:
                        mevcut_m = df_musteriler["firma_adi"].astype(str).str.strip().tolist() if not df_musteriler.empty else []
                        if direkt_firma not in mevcut_m:
                            ws_musteriler.append_row([direkt_firma, direkt_tel, "", "", "", "", "", "", ""], value_input_option="USER_ENTERED")

                    son_id = int(pd.to_numeric(df_toplar["id"]).max()) if not df_toplar.empty else 0
                    son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                    tarih = datetime.now().strftime("%d.%m.%Y")

                    yeni_top_satirlari = []
                    yeni_svk_satirlari = []
                    pdf_satirlari = []
                    eklenen_sayisi = 0
                    durum_metni = "Sevk Edildi" if islem_yonu.startswith("🚚") else "Depoda"

                    for _, r in toplar_edit.iterrows():
                        mt_val = sayi_temizle(r["metre"])
                        kg_val = sayi_temizle(r["kg"])
                        barkod_val = barkod_temizle(r.get("barkod", ""))
                        if mt_val > 0:
                            son_id += 1
                            eklenen_sayisi += 1
                            yeni_top_satirlari.append([son_id, secili_renk_no, b_ad, b_kod, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), durum_metni, barkod_val])
                            if islem_yonu.startswith("🚚"):
                                son_svk_id += 1
                                yeni_svk_satirlari.append([son_svk_id, direkt_fis_no.strip(), tarih, direkt_firma, secili_renk_no, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), son_id])
                                pdf_satirlari.append({
                                    "Kalite Adı": kalite_adi_pdf,
                                    "Renk No": str(secili_renk_no),
                                    "Renk Adı": renk_adi_pdf,
                                    "Metre (mt)": mt_val,
                                    "Kilo (kg)": kg_val
                                })

                    ws_toplar.append_rows(yeni_top_satirlari, value_input_option="USER_ENTERED")
                    if yeni_svk_satirlari:
                        ws_sevkiyat.append_rows(yeni_svk_satirlari, value_input_option="USER_ENTERED")

                onbellegi_temizle()
                del st.session_state["okunan_fis"]
                if islem_yonu.startswith("🚚"):
                    ceki_df_anlik = pd.DataFrame(pdf_satirlari)
                    pdf_bytes_anlik = pdf_olustur(ceki_df_anlik, direkt_fis_no.strip(), direkt_firma, tarih)
                    guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in direkt_firma]).strip()
                    dosya_adi_anlik = f"Ceki_Listesi_{direkt_fis_no.strip()}_{guvenli_f}.pdf"
                    st.session_state["son_sevkiyat_wa"] = {
                        "fis_no": direkt_fis_no.strip(),
                        "firma": direkt_firma,
                        "telefon": direkt_tel,
                        "top_sayisi": eklenen_sayisi,
                        "toplam_mt": toplam_mt,
                        "pdf_bytes": pdf_bytes_anlik,
                        "dosya_adi": dosya_adi_anlik
                    }
                    st.session_state["basari_mesaji"] = f"🚚 {eklenen_sayisi} Top ({toplam_mt:.2f} mt) doğrudan '{direkt_firma}' firmasına (Fiş No: {direkt_fis_no.strip()}) sevk edildi!"
                else:
                    st.session_state["basari_mesaji"] = f"✅ Başarıyla stoğa aktarıldı! ({eklenen_sayisi} Top | {toplam_mt:.2f} mt | {toplam_kg:.2f} kg)"
                st.rerun()

# === SEKME 2: STOK YÖNETİMİ ===
elif aktif_sekme == SEKMELER[1]:
    st.subheader("📦 Kalite Bazlı Top Listesi ve Manuel Düzenleme")

    with st.expander("➕ Manuel Yeni Top Ekle"):
        if df_kartela.empty:
            st.warning("Önce 'Özet, Kartela & Müşteriler' sekmesinden en az bir kartela kartı oluşturun.")
        else:
            kartela_secenekleri = df_kartela["renk_no"].astype(str) + " | " + df_kartela["kalite_ad"] + " (" + df_kartela["renk_adi"] + ")"
            m_kartela = st.selectbox("Kalite & Renk Seç", kartela_secenekleri, key="manuel_k")
            m_boyahane = st.text_input("Boyahane / Kaynak", value="Manuel Giriş", key="manuel_b")
            m_barkod = st.text_input("Barkod No (Varsa)", placeholder="Okutun veya yazın...", key="manuel_barkod")
            mc_mt, mc_kg = st.columns(2)
            with mc_mt:
                m_mt = st.number_input("Metre (mt)", min_value=0.0, step=0.5, format="%.2f", key="manuel_mt")
            with mc_kg:
                m_kg = st.number_input("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f", key="manuel_kg")
            if st.button("✅ Topu Stoğa Ekle", type="primary", use_container_width=True, key="btn_manuel_top_ekle"):
                if m_mt <= 0:
                    st.error("Metre 0'dan büyük olmalı.")
                else:
                    toplar_baslik_kontrol()
                    sec_r = m_kartela.split(" | ")[0].strip()
                    yeni_id = int(pd.to_numeric(df_toplar["id"]).max()) + 1 if not df_toplar.empty else 1
                    ws_toplar.append_row([yeni_id, sec_r, m_boyahane.strip(), "-", tr_sayi_yaz(m_mt), tr_sayi_yaz(m_kg), "Depoda", barkod_temizle(m_barkod)], value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ ID#{yeni_id} ({m_mt:.2f} mt) başarıyla stoğa eklendi!"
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

        df_k_map = df_kartela.copy()
        df_k_map["renk_no"] = df_k_map["renk_no"].astype(str)
        df_tam = df_tam.merge(df_k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        df_tam["kalite_ad"] = df_tam["kalite_ad"].fillna("Tanımsız Kalite")
        df_tam["renk_adi"] = df_tam["renk_adi"].fillna("")

        fc1, fc2 = st.columns([2, 1])
        with fc1:
            kaliteler = ["Tümü"] + sorted(df_tam["kalite_ad"].unique().tolist())
            secili_kalite = st.selectbox("Kalite Filtrele", kaliteler)
        with fc2:
            secili_durum = st.selectbox("Durum Filtrele", ["Depoda", "Tümü", "Sevk Edildi"])

        maske = pd.Series(True, index=df_tam.index)
        if secili_kalite != "Tümü":
            maske &= (df_tam["kalite_ad"] == secili_kalite)
        if secili_durum != "Tümü":
            maske &= (df_tam["durum"] == secili_durum)

        gorunen_df = df_tam[maske].copy()

        m1, m2, m3 = st.columns(3)
        m1.metric("Listelenen Top", f"{len(gorunen_df)} Top")
        m2.metric("Toplam Metre", f"{gorunen_df['metre'].sum():.2f} mt")
        m3.metric("Toplam Kilo", f"{gorunen_df['kg'].sum():.2f} kg")

        st.caption("💡 Hücrelere çift tıklayarak barkod/metre/kilo düzenleyebilir, satır başındaki kutucuğu seçip **Delete** tuşuyla top silebilirsiniz.")

        duzenlenecek_kolonlar = ["id", "barkod", "kalite_ad", "renk_no", "renk_adi", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]
        duzenlenen = st.data_editor(
            gorunen_df[duzenlenecek_kolonlar],
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            disabled=["id", "kalite_ad", "renk_adi"],
            column_config={
                "id": st.column_config.NumberColumn("Top ID", format="%d"),
                "barkod": st.column_config.TextColumn("Barkod No"),
                "kalite_ad": st.column_config.TextColumn("Kalite Adı"),
                "renk_no": st.column_config.SelectboxColumn("Renk No", options=df_k_map["renk_no"].tolist() if not df_k_map.empty else None),
                "renk_adi": st.column_config.TextColumn("Renk Adı"),
                "boyahane": st.column_config.TextColumn("Boyahane"),
                "boyahane_kodu": st.column_config.TextColumn("Boyahane Kodu"),
                "metre": st.column_config.NumberColumn("Metre (mt)", min_value=0.0, step=0.1, format="%.2f"),
                "kg": st.column_config.NumberColumn("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f"),
                "durum": st.column_config.SelectboxColumn("Durum", options=["Depoda", "Sevk Edildi"], default="Depoda"),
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

                birlesik = pd.concat([diger_satirlar, guncel_parca], ignore_index=True)
                birlesik["id"] = pd.to_numeric(birlesik["id"]).astype(int)
                birlesik = birlesik.sort_values("id")

                satirlar_listesi = [TOPLAR_KOLONLARI]
                for _, r in birlesik.iterrows():
                    satirlar_listesi.append([
                        int(r["id"]),
                        str(r["renk_no"]).strip(),
                        str(r["boyahane"] if pd.notna(r["boyahane"]) else "").strip(),
                        str(r["boyahane_kodu"] if pd.notna(r["boyahane_kodu"]) else "").strip(),
                        tr_sayi_yaz(r["metre"]),
                        tr_sayi_yaz(r["kg"]),
                        str(r["durum"]).strip(),
                        barkod_temizle(r.get("barkod", ""))
                    ])

                ws_toplar.clear()
                ws_toplar.update("A1", satirlar_listesi, value_input_option="USER_ENTERED")
            onbellegi_temizle()
            st.session_state["basari_mesaji"] = "✅ Stok tablosundaki tüm değişiklikler başarıyla kaydedildi!"
            st.rerun()

# === SEKME 3: SEVKİYAT YAP (BARKOD KAMERA + MANUEL HİBRİT SEPET) ===
elif aktif_sekme == SEKMELER[2]:
    st.subheader("🚚 Müşteriye Sevkiyat Çıkışı")
    if df_toplar.empty:
        st.info("Depoda stok bulunmuyor.")
    else:
        df_toplar["id_str"] = df_toplar["id"].astype(str).str.strip()
        df_toplar["metre"] = df_toplar["metre"].apply(sayi_temizle)
        df_toplar["kg"] = df_toplar["kg"].apply(sayi_temizle)
        df_toplar["barkod_temiz"] = df_toplar["barkod"].apply(barkod_temizle) if "barkod" in df_toplar.columns else ""

        depoda = df_toplar[df_toplar["durum"] == "Depoda"].copy()
        depoda["renk_no"] = depoda["renk_no"].astype(str)
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
        depoda = depoda.merge(df_kartela, on="renk_no", how="left")
        depoda["kalite_ad"] = depoda["kalite_ad"].fillna("Tanımsız Kalite")
        depoda["renk_adi"] = depoda["renk_adi"].fillna("")

        if depoda.empty:
            st.warning("Depoda sevk edilecek top kalmadı.")
        else:
            if "svk_sepet_idler" not in st.session_state:
                st.session_state["svk_sepet_idler"] = []

            # Depoda olmayan top ID'lerini sepetten temizle
            depoda_id_set = set(depoda["id_str"].tolist())
            st.session_state["svk_sepet_idler"] = [tid for tid in st.session_state["svk_sepet_idler"] if tid in depoda_id_set]

            c1, c2 = st.columns(2)
            with c1:
                firma, yeni_svk_musteri, svk_musteri_tel = musteri_secici_bileseni(
                    df_musteriler, df_sevkiyat, key_prefix="svk", etiket="1. Müşteri / Firma (İlk 2 harfi yazın)"
                )
            with c2:
                fis_no = st.text_input("Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="svk_fis_no")

            # --- BÖLÜM A: KAMERA & BARKOD İLE HIZLI TOP EKLEME ---
            with st.expander("📷 Barkod Okutarak Top Ekle (Kamera / El Terminali)", expanded=True):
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
                            mt_bilgi = eslesen_depoda.iloc[0]["metre"]
                            st.session_state["barkod_uyari"] = ("success", f"✅ Sepete Eklendi: **{girilen}** ({k_bilgi} - {mt_bilgi:.2f} mt)")
                            if "svk_aktif_filtre" in st.session_state:
                                del st.session_state["svk_aktif_filtre"]
                    else:
                        sevk_edilen_kontrol = df_toplar[(df_toplar["barkod_temiz"] == girilen) & (df_toplar["durum"] != "Depoda")]
                        if not sevk_edilen_kontrol.empty:
                            st.session_state["barkod_uyari"] = ("error", f"❌ **{girilen}** barkodlu top daha önce sevk edilmiş!")
                        else:
                            st.session_state["barkod_uyari"] = ("error", f"❌ **{girilen}** barkodu depodaki toplar arasında bulunamadı! Aşağıdan manuel seçebilirsiniz.")

                st.text_input(
                    "Okunan / Girilen Barkod No",
                    placeholder="Kamera otomatik doldurur veya barkodu yazıp Enter'a basın...",
                    key="svk_barkod_input",
                    on_change=barkod_giris_islendi
                )

                if "barkod_uyari" in st.session_state:
                    tip, mesaj = st.session_state["barkod_uyari"]
                    if tip == "success":
                        st.success(mesaj)
                    elif tip == "warning":
                        st.warning(mesaj)
                    else:
                        st.error(mesaj)
                    del st.session_state["barkod_uyari"]

            # --- BÖLÜM B: MANUEL KALİTE / RENK SEÇİMİ (BARKODU OKUNMAYAN TOPLAR İÇİN) ---
            with st.expander("📋 Manuel Listeden Top Seç / Ekle (Barkodu Okunmayan Toplar)", expanded=True):
                sc1, sc2 = st.columns(2)
                with sc1:
                    mevcut_kaliteler = sorted(depoda["kalite_ad"].unique().tolist())
                    sec_svk_kalite = st.selectbox("Kalite Adı Seçin", mevcut_kaliteler)
                with sc2:
                    kalite_stok = depoda[depoda["kalite_ad"] == sec_svk_kalite].copy()
                    kalite_stok["renk_secenek"] = kalite_stok["renk_no"] + (" (" + kalite_stok["renk_adi"] + ")").where(kalite_stok["renk_adi"] != "", "")
                    renk_secenekleri = ["Tümü"] + sorted(kalite_stok["renk_secenek"].unique().tolist())
                    sec_svk_renk = st.selectbox("Renk No Seçin", renk_secenekleri)

                if sec_svk_renk != "Tümü":
                    sec_renk_kodu = sec_svk_renk.split(" (")[0].strip()
                    filtrelenmis_stok = kalite_stok[kalite_stok["renk_no"] == sec_renk_kodu].copy()
                else:
                    filtrelenmis_stok = kalite_stok.copy()

                filtre_anahtari = f"{sec_svk_kalite}_{sec_svk_renk}"
                mevcut_idler_listesi = pd.to_numeric(filtrelenmis_stok["id"]).astype(int).tolist()
                sepet_int_set = {int(x) for x in st.session_state["svk_sepet_idler"] if str(x).isdigit()}

                if st.session_state.get("svk_aktif_filtre") != filtre_anahtari or set(st.session_state.get("svk_tablo_df", pd.DataFrame()).get("Top ID", [])) != set(mevcut_idler_listesi):
                    st.session_state["svk_aktif_filtre"] = filtre_anahtari
                    st.session_state["svk_tumunu_sec_chk"] = all(tid in sepet_int_set for tid in mevcut_idler_listesi) and len(mevcut_idler_listesi) > 0
                    st.session_state["svk_tablo_df"] = pd.DataFrame({
                        "Seç": [tid in sepet_int_set for tid in mevcut_idler_listesi],
                        "Top ID": mevcut_idler_listesi,
                        "Barkod": filtrelenmis_stok["barkod_temiz"].values,
                        "Renk No": filtrelenmis_stok["renk_no"].values,
                        "Metre (mt)": filtrelenmis_stok["metre"].values,
                        "Kilo (kg)": filtrelenmis_stok["kg"].values,
                    })

                def tumunu_sec_degisti():
                    durum = st.session_state["svk_tumunu_sec_chk"]
                    df_tmp = st.session_state["svk_tablo_df"].copy()
                    df_tmp["Seç"] = durum
                    st.session_state["svk_tablo_df"] = df_tmp
                    guncel_sepet = set(st.session_state["svk_sepet_idler"])
                    for tid in df_tmp["Top ID"].tolist():
                        tid_s = str(tid)
                        if durum:
                            guncel_sepet.add(tid_s)
                        else:
                            guncel_sepet.discard(tid_s)
                    st.session_state["svk_sepet_idler"] = list(guncel_sepet)
                    if "svk_editor_widget" in st.session_state:
                        del st.session_state["svk_editor_widget"]

                st.checkbox(
                    f"Listelenen tüm topları seç ({len(mevcut_idler_listesi)} top)",
                    key="svk_tumunu_sec_chk",
                    on_change=tumunu_sec_degisti
                )

                kompakt_yukseklik = min(240, max(110, 38 + len(st.session_state["svk_tablo_df"]) * 34))

                duzenlenen_secim = st.data_editor(
                    st.session_state["svk_tablo_df"],
                    use_container_width=True,
                    hide_index=True,
                    height=kompakt_yukseklik,
                    disabled=["Top ID", "Barkod", "Renk No", "Metre (mt)", "Kilo (kg)"],
                    column_config={
                        "Seç": st.column_config.CheckboxColumn("Seç", default=False, width="small"),
                        "Top ID": st.column_config.NumberColumn("ID", format="%d", width="small"),
                        "Barkod": st.column_config.TextColumn("Barkod", width="medium"),
                        "Renk No": st.column_config.TextColumn("Renk", width="small"),
                        "Metre (mt)": st.column_config.NumberColumn("Metre", format="%.2f", width="small"),
                        "Kilo (kg)": st.column_config.NumberColumn("Kilo", format="%.2f", width="small"),
                    },
                    key="svk_editor_widget"
                )

                # Tablodaki tik değişikliklerini ortak sepet ile senkronize et
                tablo_idler_str = [str(x) for x in duzenlenen_secim["Top ID"].tolist()]
                tablo_secililer_str = {str(x) for x in duzenlenen_secim[duzenlenen_secim["Seç"] == True]["Top ID"].tolist()}
                yeni_sepet = [tid for tid in st.session_state["svk_sepet_idler"] if tid not in tablo_idler_str]
                for tid in tablo_idler_str:
                    if tid in tablo_secililer_str:
                        yeni_sepet.append(tid)
                st.session_state["svk_sepet_idler"] = yeni_sepet

            # --- BÖLÜM C: ORTAK SEVK SEPETİ (BARKOD + MANUEL BİRLEŞİK) ---
            secili_idler = st.session_state["svk_sepet_idler"]
            sepet_df = depoda[depoda["id_str"].isin(secili_idler)].copy()

            st.markdown("---")
            st.markdown("#### 🛒 Sevk Sepeti (Kamera + Manuel Seçimler)")

            if not sepet_df.empty:
                st.success(f"🛒 **Toplam Sepet:** {len(sepet_df)} Top  |  **{sepet_df['metre'].sum():.2f} mt**  |  **{sepet_df['kg'].sum():.2f} kg**")
                sepet_gosterim = pd.DataFrame({
                    "ID": pd.to_numeric(sepet_df["id"]).astype(int),
                    "Barkod": sepet_df["barkod_temiz"].replace("", "-"),
                    "Kalite": sepet_df["kalite_ad"],
                    "Renk No": sepet_df["renk_no"],
                    "Metre (mt)": sepet_df["metre"],
                    "Kilo (kg)": sepet_df["kg"],
                })
                st.dataframe(sepet_gosterim, use_container_width=True, hide_index=True)

                if st.button("🧹 Sepeti Temizle", use_container_width=True, key="btn_sepet_temizle"):
                    st.session_state["svk_sepet_idler"] = []
                    if "svk_aktif_filtre" in st.session_state:
                        del st.session_state["svk_aktif_filtre"]
                    st.rerun()
            else:
                st.info("Sepet şu an boş. Yukarıdan kamera ile barkod okutabilir veya listeden top seçebilirsiniz.")

            parca_kesim = st.checkbox("Tek toptan parça kesilecek")
            kesilecek_mt = 0.0
            if parca_kesim and len(sepet_df) == 1:
                tek_mt = float(sepet_df.iloc[0]["metre"])
                kesilecek_mt = st.number_input("Kesilecek Metre", min_value=0.1, max_value=tek_mt, step=1.0)

            if st.button("🚚 Sevkiyatı Onayla", type="primary", use_container_width=True):
                if not firma or sepet_df.empty:
                    st.error("Müşteri seçimi ve en az 1 top eklenmesi zorunludur.")
                else:
                    with st.spinner("Sevkiyat işleniyor..."):
                        sevkiyat_baslik_kontrol()
                        if yeni_svk_musteri and firma:
                            mevcut_m = df_musteriler["firma_adi"].astype(str).str.strip().tolist() if not df_musteriler.empty else []
                            if firma not in mevcut_m:
                                ws_musteriler.append_row([firma, svk_musteri_tel, "", "", "", "", "", "", ""], value_input_option="USER_ENTERED")

                        tarih = datetime.now().strftime("%d.%m.%Y")
                        son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                        svk_rows = []
                        pdf_satirlari = []
                        guncellenecek_hucreler = []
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
                                kalan_mt = round(float(satir["metre"]) - svk_mt, 2)
                                kalan_kg = round(float(satir["kg"]) - svk_kg, 2)
                                guncellenecek_hucreler.append(gspread.Cell(satir_no, 5, tr_sayi_yaz(kalan_mt)))
                                guncellenecek_hucreler.append(gspread.Cell(satir_no, 6, tr_sayi_yaz(kalan_kg)))
                            else:
                                svk_mt = float(satir["metre"])
                                svk_kg = float(satir["kg"])
                                guncellenecek_hucreler.append(gspread.Cell(satir_no, 7, "Sevk Edildi"))

                            son_svk_id += 1
                            svk_rows.append([son_svk_id, fis_no.strip(), tarih, firma, satir["renk_no"], tr_sayi_yaz(svk_mt), tr_sayi_yaz(svk_kg), int(hedef_id)])
                            pdf_satirlari.append({
                                "Kalite Adı": str(satir["kalite_ad"]),
                                "Renk No": str(satir["renk_no"]),
                                "Renk Adı": str(satir["renk_adi"]),
                                "Metre (mt)": svk_mt,
                                "Kilo (kg)": svk_kg
                            })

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
                        "fis_no": fis_no.strip(),
                        "firma": firma,
                        "telefon": svk_musteri_tel,
                        "top_sayisi": len(ceki_df_anlik),
                        "toplam_mt": float(ceki_df_anlik["Metre (mt)"].sum()),
                        "pdf_bytes": pdf_bytes_anlik,
                        "dosya_adi": dosya_adi_anlik
                    }
                    st.session_state["basari_mesaji"] = f"✅ Sevkiyat (Fiş No: {fis_no.strip()} → {firma}) tamamlandı! Aşağıdan PDF dosyasını doğrudan WhatsApp ile gönderebilirsiniz."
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

        k_map = df_kartela.copy()
        k_map["renk_no"] = k_map["renk_no"].astype(str)
        svk_tam = svk_tam.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        svk_tam["kalite_ad"] = svk_tam["kalite_ad"].fillna("-")
        svk_tam["renk_adi"] = svk_tam["renk_adi"].fillna("")

        ozet_liste = []
        for fis_no_grp, grp in svk_tam.groupby("fis_no", sort=False):
            kumaslar_str = ", ".join(sorted(grp["kalite_ad"].unique().tolist()))
            renkler_str = ", ".join(sorted(grp["renk_no"].unique().tolist()))
            tarih_str = str(grp["tarih"].iloc[0])
            tarih_dt = pd.to_datetime(tarih_str, format="%d.%m.%Y", errors="coerce")
            ozet_liste.append({
                "Tarih": tarih_dt if pd.notna(tarih_dt) else pd.NaT,
                "Tarih_Metin": tarih_str,
                "Fiş No": str(fis_no_grp),
                "Müşteri / Firma": str(grp["firma"].iloc[0]),
                "Kumaşlar": kumaslar_str,
                "Renkler": renkler_str,
                "Top": len(grp),
                "Metre (mt)": round(grp["metre_num"].sum(), 2),
                "Kilo (kg)": round(grp["kg_num"].sum(), 2),
            })

        fis_ozet_df = pd.DataFrame(ozet_liste).iloc[::-1].reset_index(drop=True)

        arama_metni = st.text_input(
            "🔍 Çeki Listesi Ara (Müşteri, kumaş, renk veya fiş no)",
            placeholder="Örn: İpekyol, Tafta, 5321, 1001...",
            key="ceki_arama"
        )

        if arama_metni.strip():
            q = tr_kucuk(arama_metni.strip())
            maske_arama = (
                fis_ozet_df["Müşteri / Firma"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Kumaşlar"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Renkler"].apply(lambda x: q in tr_kucuk(x)) |
                fis_ozet_df["Fiş No"].apply(lambda x: q in tr_kucuk(x))
            )
            gosterilen_fisler = fis_ozet_df[maske_arama].reset_index(drop=True)
        else:
            gosterilen_fisler = fis_ozet_df.copy()

        if gosterilen_fisler.empty:
            st.warning("Aramanızla eşleşen çeki listesi bulunamadı.")
        else:
            st.caption("💡 Sütun başlıklarına tıklayarak sıralayabilir; işlem yapmak istediğiniz çeki listesine dokunabilirsiniz.")

            secim_olayi = st.dataframe(
                gosterilen_fisler[["Tarih", "Fiş No", "Müşteri / Firma", "Kumaşlar", "Top", "Metre (mt)", "Kilo (kg)"]],
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                column_config={
                    "Tarih": st.column_config.DateColumn("Tarih", format="DD.MM.YYYY", width="small"),
                    "Fiş No": st.column_config.TextColumn("Fiş No", width="small"),
                    "Müşteri / Firma": st.column_config.TextColumn("Müşteri / Firma", width="medium"),
                    "Kumaşlar": st.column_config.TextColumn("Kumaşlar", width="large"),
                    "Top": st.column_config.NumberColumn("Top", format="%d", width="small"),
                    "Metre (mt)": st.column_config.NumberColumn("Metre (mt)", format="%.2f", width="small"),
                    "Kilo (kg)": st.column_config.NumberColumn("Kilo (kg)", format="%.2f", width="small"),
                },
                key="ceki_tablosu_secim"
            )

            secili_satir_indeksleri = secim_olayi.selection.rows if secim_olayi and secim_olayi.selection else []
            secili_idx = secili_satir_indeksleri[0] if secili_satir_indeksleri else 0
            if secili_idx >= len(gosterilen_fisler):
                secili_idx = 0

            secili_fis_satiri = gosterilen_fisler.iloc[secili_idx]
            sec_fis_no = secili_fis_satiri["Fiş No"]
            firma_adi_secili = secili_fis_satiri["Müşteri / Firma"]
            tarih_secili = secili_fis_satiri["Tarih_Metin"]
            musteri_tel_secili = musteri_telefon_bul(df_musteriler, firma_adi_secili)

            st.markdown("---")
            st.markdown(f"#### 📋 Fiş #{sec_fis_no} — {firma_adi_secili} ({tarih_secili})")

            y_col1, y_col2 = st.columns(2)
            with y_col1:
                if st.button("✏️ Düzenle", use_container_width=True, key="btn_duzenle_tetik"):
                    if st.session_state.get("duzenleme_modu_fis") == sec_fis_no:
                        del st.session_state["duzenleme_modu_fis"]
                    else:
                        st.session_state["duzenleme_modu_fis"] = sec_fis_no
                        if "iptal_onay_fis" in st.session_state:
                            del st.session_state["iptal_onay_fis"]
            with y_col2:
                if st.button("🗑️ Sil / İptal", use_container_width=True, key="btn_iptal_tetik"):
                    st.session_state["iptal_onay_fis"] = sec_fis_no
                    if "duzenleme_modu_fis" in st.session_state:
                        del st.session_state["duzenleme_modu_fis"]

            if st.session_state.get("iptal_onay_fis") == sec_fis_no:
                st.warning(
                    f"⚠️ **Dikkat:** **{sec_fis_no}** numaralı çeki listesini iptal edip sildiğinizde, "
                    f"**içindeki toplar stoğa ('Depoda') tekrar geri eklenecektir.** Devam etmek istiyor musunuz?"
                )
                onay_c1, onay_c2 = st.columns(2)
                with onay_c1:
                    if st.button("✅ Evet, İptal Et", type="primary", use_container_width=True, key="btn_iptal_onayla"):
                        with st.spinner("Çeki listesi iptal ediliyor ve toplar stoğa geri ekleniyor..."):
                            iade_adedi = ceki_listesi_iptal_ve_stoga_iade(sec_fis_no)
                        onbellegi_temizle()
                        del st.session_state["iptal_onay_fis"]
                        st.session_state["basari_mesaji"] = f"♻️ Fiş No **{sec_fis_no}** iptal edildi ve **{iade_adedi} top** stoğa tekrar geri eklendi!"
                        st.rerun()
                with onay_c2:
                    if st.button("❌ Vazgeç", use_container_width=True, key="btn_iptal_vazgec"):
                        del st.session_state["iptal_onay_fis"]
                        st.rerun()

            detay = svk_tam[svk_tam["fis_no"] == sec_fis_no].copy()

            if st.session_state.get("duzenleme_modu_fis") == sec_fis_no:
                with st.container(border=True):
                    st.markdown("#### ✏️ Çeki Listesi Düzenleme")
                    st.caption("Müşteri/tarih değiştirebilir, tablodan metre/kilo düzeltebilir, satır silerek topu stoğa geri gönderebilir veya depodan yeni top ekleyebilirsiniz.")

                    dc1, dc2, dc3 = st.columns([2, 1, 1])
                    with dc1:
                        duz_firma, duz_yeni_mi, duz_yeni_tel = musteri_secici_bileseni(
                            df_musteriler, df_sevkiyat, key_prefix=f"duz_{sec_fis_no}", etiket="Müşteri / Firma", varsayilan_firma=firma_adi_secili
                        )
                    with dc2:
                        duz_fis_no = st.text_input("Fiş No", value=sec_fis_no, key=f"duz_fis_no_{sec_fis_no}")
                    with dc3:
                        duz_tarih = st.text_input("Tarih", value=tarih_secili, key=f"duz_tarih_{sec_fis_no}")

                    duz_tablo_ham = pd.DataFrame({
                        "svk_id": detay["id"].values,
                        "top_id": detay["top_id"].values if "top_id" in detay.columns else [""] * len(detay),
                        "Kalite Adı": detay["kalite_ad"].values,
                        "Renk No": detay["renk_no"].values,
                        "Metre (mt)": detay["metre_num"].values,
                        "Kilo (kg)": detay["kg_num"].values,
                    })

                    st.markdown("**Mevcut Kalemler** *(Satır silmek için sol kutucuğu seçip Delete tuşuna basın)*")
                    duzenlenen_kalemler = st.data_editor(
                        duz_tablo_ham,
                        num_rows="dynamic",
                        use_container_width=True,
                        hide_index=True,
                        disabled=["svk_id", "top_id", "Kalite Adı"],
                        column_config={
                            "svk_id": st.column_config.TextColumn("Kayıt ID", width="small"),
                            "top_id": st.column_config.TextColumn("Top ID", width="small"),
                            "Kalite Adı": st.column_config.TextColumn("Kalite Adı"),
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
                        depodaki_bos_toplar["etiket"] = (
                            "Top #" + depodaki_bos_toplar["id"].astype(str)
                            + " | " + depodaki_bos_toplar["kalite_ad"]
                            + " (" + depodaki_bos_toplar["renk_no"] + ") - "
                            + depodaki_bos_toplar["metre"].astype(str) + " mt / "
                            + depodaki_bos_toplar["kg"].astype(str) + " kg"
                        )
                        secilen_ek_etiketler = st.multiselect(
                            "➕ Depodan Yeni Top Ekle (Opsiyonel)",
                            options=depodaki_bos_toplar["etiket"].tolist(),
                            key=f"ceki_ek_top_{sec_fis_no}"
                        )
                        eklenecek_top_idler = [e.split(" | ")[0].replace("Top #", "").strip() for e in secilen_ek_etiketler]

                    k_btn1, k_btn2 = st.columns(2)
                    with k_btn1:
                        if st.button("💾 Kaydet", type="primary", use_container_width=True, key=f"btn_duz_kaydet_{sec_fis_no}"):
                            if not duz_firma or not duz_fis_no.strip():
                                st.error("Müşteri adı ve Fiş No boş bırakılamaz.")
                            else:
                                with st.spinner("Çeki listesi ve stok güncelleniyor..."):
                                    if duz_yeni_mi and duz_firma:
                                        mevcut_m = df_musteriler["firma_adi"].astype(str).str.strip().tolist() if not df_musteriler.empty else []
                                        if duz_firma not in mevcut_m:
                                            ws_musteriler.append_row([duz_firma, duz_yeni_tel, "", "", "", "", "", "", ""], value_input_option="USER_ENTERED")

                                    iade_edilen, eklenen = ceki_listesi_guncelle(
                                        eski_fis_no=sec_fis_no,
                                        yeni_fis_no=duz_fis_no,
                                        yeni_firma=duz_firma,
                                        yeni_tarih=duz_tarih,
                                        guncel_satirlar_df=duzenlenen_kalemler,
                                        eklenecek_yeni_top_idler=eklenecek_top_idler
                                    )
                                onbellegi_temizle()
                                del st.session_state["duzenleme_modu_fis"]
                                ek_not = []
                                if iade_edilen > 0:
                                    ek_not.append(f"{iade_edilen} top stoğa geri alındı")
                                if eklenen > 0:
                                    ek_not.append(f"{eklenen} yeni top eklendi")
                                detay_mesaj = f" ({', '.join(ek_not)})" if ek_not else ""
                                st.session_state["basari_mesaji"] = f"✅ Çeki listesi (**{duz_fis_no.strip()}**) güncellendi{detay_mesaj}!"
                                st.rerun()
                    with k_btn2:
                        if st.button("❌ İptal", use_container_width=True, key=f"btn_duz_iptal_{sec_fis_no}"):
                            del st.session_state["duzenleme_modu_fis"]
                            st.rerun()

            ceki_df = pd.DataFrame({
                "Kalite Adı": detay["kalite_ad"],
                "Renk No": detay["renk_no"],
                "Renk Adı": detay["renk_adi"],
                "Metre (mt)": detay["metre_num"],
                "Kilo (kg)": detay["kg_num"]
            })

            st.dataframe(ceki_df, use_container_width=True, hide_index=True)

            st.markdown("#### Kumaş Toplamı")
            ozet_grup = ceki_df.groupby("Kalite Adı", as_index=False).agg(
                Top=("Metre (mt)", "count"),
                Toplam_Mt=("Metre (mt)", "sum"),
                Toplam_Kg=("Kilo (kg)", "sum")
            )
            for _, g in ozet_grup.iterrows():
                st.write(f"• **{g['Kalite Adı']}:** {int(g['Top'])} Top | **{g['Toplam_Mt']:.2f} mt** | {g['Toplam_Kg']:.2f} kg")

            pdf_bytes = pdf_olustur(ceki_df, sec_fis_no, firma_adi_secili, tarih_secili)
            guvenli_firma = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma_adi_secili]).strip()
            dosya_adi_pdf = f"Ceki_Listesi_{sec_fis_no}_{guvenli_firma}.pdf"

            st.markdown("#### Çeki Listesi İşlemleri")

            row1_c1, row1_c2 = st.columns(2)
            with row1_c1:
                pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi_pdf, key_suffix=f"prev_{sec_fis_no}")
            with row1_c2:
                if st.button("💾 Kaydet", use_container_width=True, key="btn_kaydet"):
                    with st.spinner("Google Drive'a kaydediliyor..."):
                        try:
                            pdf_drive_kaydet(pdf_bytes, dosya_adi_pdf)
                            st.session_state["kayit_sonucu"] = f"✅ Google Drive → **Haccar_Ceki_Listeleri/{dosya_adi_pdf}** olarak kaydedildi!"
                        except Exception as e:
                            st.session_state["kayit_sonucu"] = f"⚠️ Drive kayıt hatası: {e}"

            row2_c1, row2_c2 = st.columns(2)
            with row2_c1:
                st.download_button(
                    label="📥 PDF İndir",
                    data=pdf_bytes,
                    file_name=dosya_adi_pdf,
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True,
                    key="btn_indir"
                )
            with row2_c2:
                whatsapp_pdf_gonder_butonu_ciz(
                    pdf_bytes=pdf_bytes,
                    dosya_adi=dosya_adi_pdf,
                    firma_adi=firma_adi_secili,
                    telefon_raw=musteri_tel_secili,
                    buton_etiketi="📲 WhatsApp",
                    key_suffix=f"ceki_{sec_fis_no}"
                )

            if musteri_tel_secili:
                st.caption(f"📞 Müşteri WhatsApp No: **{musteri_tel_secili}**")

            if "kayit_sonucu" in st.session_state:
                st.info(st.session_state["kayit_sonucu"])
                del st.session_state["kayit_sonucu"]

# === SEKME 5: RENK EŞLEŞTİRME ===
elif aktif_sekme == SEKMELER[4]:
    st.subheader("🔗 Boyahane → Kartela Renk Eşleştirme Havuzu")
    st.dataframe(df_eslestirme, use_container_width=True, hide_index=True)

# === SEKME 6: ÖZET, KARTELA & MÜŞTERİLER ===
elif aktif_sekme == SEKMELER[5]:
    c1, c2 = st.columns([1, 2])
    with c1:
        st.subheader("Yeni Kartela Kartı")
        r_no = st.text_input("Renk No (Benzersiz)")
        k_ad = st.text_input("Kalite Adı")
        r_ad = st.text_input("Renk Açıklaması")
        if st.button("Kartı Kaydet"):
            if r_no and k_ad:
                if not df_kartela.empty and r_no.strip() in df_kartela["renk_no"].astype(str).values:
                    st.error("Bu Renk No zaten kayıtlı!")
                else:
                    ws_kartela.append_row([r_no.strip(), k_ad.strip(), r_ad.strip()], value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ {r_no.strip()} - {k_ad.strip()} kartelaya eklendi!"
                    st.rerun()
    with c2:
        st.subheader("Anlık Depo Özeti")
        if not df_kartela.empty:
            if not df_toplar.empty:
                dep = df_toplar[df_toplar["durum"] == "Depoda"].copy()
                dep["renk_no"] = dep["renk_no"].astype(str)
                dep["metre"] = dep["metre"].apply(sayi_temizle)
                dep["kg"] = dep["kg"].apply(sayi_temizle)
                grp = dep.groupby("renk_no", as_index=False).agg(Top=("id", "count"), Metre=("metre", "sum"), Kg=("kg", "sum"))
                df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
                stok_ozet = df_kartela.merge(grp, on="renk_no", how="left").fillna(0)
            else:
                stok_ozet = df_kartela.copy()
                stok_ozet["Top"] = 0
                stok_ozet["Metre"] = 0.0
                stok_ozet["Kg"] = 0.0
            st.dataframe(stok_ozet, use_container_width=True, hide_index=True)

    st.markdown("---")
    st.subheader("👥 Müşteri Listesi & Cari Bilgileri")
    mc1, mc2 = st.columns([1, 1.5])

    with mc1:
        st.markdown("**Excel Şablonundan Toplu Müşteri Yükle**")
        st.caption("Sütun sırası: `1. Müşteri ve Tedarikçi İsmi` | `2. E-posta` | `3. Adres` | `4. İl` | `5. İlçe` | `6. Telefon` | `7. Faks (Atlanır)` | `8. Vergi Dairesi` | `9. Vergi Numarası`")
        musteri_dosya = st.file_uploader("Müşteri Excel / CSV dosyasını seçin", type=["xlsx", "xls", "csv"], key="musteri_excel_uploader")

        if st.button("📥 Excel'den Müşterileri İçeri Al", type="primary", use_container_width=True):
            if musteri_dosya is None:
                st.warning("Lütfen önce bir Excel veya CSV dosyası seçin.")
            else:
                try:
                    if musteri_dosya.name.endswith(".csv"):
                        yuklenen_df = pd.read_csv(musteri_dosya, dtype=str, header=None)
                    else:
                        yuklenen_df = pd.read_excel(musteri_dosya, dtype=str, header=None)

                    ayristirilanlar = musteri_excel_ayristir(yuklenen_df)
                    if not ayristirilanlar:
                        st.warning("Dosyada içe aktarılacak geçerli müşteri satırı bulunamadı.")
                    else:
                        mevcut_sozluk = {}
                        if not df_musteriler.empty:
                            for _, r in df_musteriler.iterrows():
                                f_key = metin_hucre_temizle(r.get("firma_adi", ""))
                                if f_key:
                                    mevcut_sozluk[f_key] = {k: metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI}

                        yeni_sayisi = 0
                        guncellenen_sayisi = 0

                        for kayit in ayristirilanlar:
                            f_ad = kayit["firma_adi"]
                            if f_ad in mevcut_sozluk:
                                for k in MUSTERI_KOLONLARI:
                                    if k != "firma_adi" and kayit.get(k):
                                        mevcut_sozluk[f_ad][k] = kayit[k]
                                guncellenen_sayisi += 1
                            else:
                                mevcut_sozluk[f_ad] = kayit
                                yeni_sayisi += 1

                        tum_satirlar = [MUSTERI_KOLONLARI]
                        for _, veri_dict in mevcut_sozluk.items():
                            tum_satirlar.append([veri_dict.get(k, "") for k in MUSTERI_KOLONLARI])

                        ws_musteriler.clear()
                        ws_musteriler.update("A1", tum_satirlar, value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ Excel işlendi: **{yeni_sayisi} yeni müşteri** eklendi, **{guncellenen_sayisi} mevcut müşteri** güncellendi!"
                        st.rerun()
                except Exception as e:
                    st.error(f"Excel dosyası okunurken hata oluştu: {e}")

        st.markdown("---")
        with st.expander("➕ Tekli Müşteri Ekle"):
            tc1, tc2 = st.columns(2)
            with tc1:
                tek_firma = st.text_input("Müşteri / Firma Adı", placeholder="Örn: İpekyol Giyim", key="tek_firma")
                tek_eposta = st.text_input("E-posta", key="tek_eposta")
                tek_il = st.text_input("İl", key="tek_il")
                tek_vd = st.text_input("Vergi Dairesi", key="tek_vd")
            with tc2:
                tek_tel = st.text_input("WhatsApp Telefon No", placeholder="Örn: 0532 123 45 67", key="tek_tel")
                tek_adres = st.text_input("Adres", key="tek_adres")
                tek_ilce = st.text_input("İlçe", key="tek_ilce")
                tek_vn = st.text_input("Vergi Numarası", key="tek_vn")

            if st.button("Müşteriyi Kaydet", key="btn_tek_musteri", use_container_width=True):
                if not tek_firma.strip():
                    st.error("Müşteri adı boş olamaz.")
                else:
                    mevcut_set = set(df_musteriler["firma_adi"].dropna().astype(str).str.strip().tolist()) if not df_musteriler.empty else set()
                    if tek_firma.strip() in mevcut_set:
                        st.warning("Bu müşteri zaten kayıtlı! Sağdaki tablodan bilgilerini düzenleyebilirsiniz.")
                    else:
                        ws_musteriler.append_row([
                            tek_firma.strip(),
                            tek_tel.strip(),
                            tek_eposta.strip(),
                            tek_adres.strip(),
                            tek_il.strip(),
                            tek_ilce.strip(),
                            tek_vd.strip(),
                            tek_vn.strip(),
                            ""
                        ], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ {tek_firma.strip()} müşteri listesine eklendi!"
                        st.rerun()

    with mc2:
        st.markdown(f"**Kayıtlı Müşteri Havuzu ({len(df_musteriler)} Cari)**")
        if df_musteriler.empty:
            st.info("Henüz kayıtlı müşteri yok. Sol taraftan Excel dosyanızı yükleyebilirsiniz.")
        else:
            gosterim_kolonlari = ["firma_adi", "telefon", "eposta", "il", "ilce", "vergi_dairesi", "vergi_no", "adres"]
            duzenlenen_musteriler = st.data_editor(
                df_musteriler[gosterim_kolonlari].copy(),
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                height=340,
                column_config={
                    "firma_adi": st.column_config.TextColumn("Müşteri / Firma Adı"),
                    "telefon": st.column_config.TextColumn("Telefon"),
                    "eposta": st.column_config.TextColumn("E-posta"),
                    "il": st.column_config.TextColumn("İl"),
                    "ilce": st.column_config.TextColumn("İlçe"),
                    "vergi_dairesi": st.column_config.TextColumn("Vergi Dairesi"),
                    "vergi_no": st.column_config.TextColumn("Vergi No"),
                    "adres": st.column_config.TextColumn("Adres"),
                },
                key="musteri_editor"
            )
            if st.button("💾 Müşteri Tablosu Değişikliklerini Kaydet", use_container_width=True, key="btn_musteri_guncelle"):
                with st.spinner("Müşteri listesi güncelleniyor..."):
                    temiz_m = duzenlenen_musteriler[duzenlenen_musteriler["firma_adi"].notna() & (duzenlenen_musteriler["firma_adi"].astype(str).str.strip() != "")]
                    satirlar = [MUSTERI_KOLONLARI]
                    for _, r in temiz_m.iterrows():
                        satirlar.append([
                            metin_hucre_temizle(r.get("firma_adi", "")),
                            metin_hucre_temizle(r.get("telefon", "")),
                            metin_hucre_temizle(r.get("eposta", "")),
                            metin_hucre_temizle(r.get("adres", "")),
                            metin_hucre_temizle(r.get("il", "")),
                            metin_hucre_temizle(r.get("ilce", "")),
                            metin_hucre_temizle(r.get("vergi_dairesi", "")),
                            metin_hucre_temizle(r.get("vergi_no", "")),
                            ""
                        ])
                    ws_musteriler.clear()
                    ws_musteriler.update("A1", satirlar, value_input_option="USER_ENTERED")
                onbellegi_temizle()
                st.session_state["basari_mesaji"] = "✅ Müşteri ve cari bilgileri güncellendi!"
                st.rerun()
