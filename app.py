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

st.set_page_config(page_title="Haccar Tekstil | Stok & Sevkiyat", layout="wide")

# Mobil uyumlu dokunmatik alan iyileştirmesi
st.markdown("""
<style>
    div[data-testid="stDataEditor"] td, div[data-testid="stDataFrame"] td {
        padding-top: 8px !important;
        padding-bottom: 8px !important;
        font-size: 15px !important;
    }
    button[kind="primary"], button[kind="secondary"] {
        min-height: 46px !important;
        font-size: 15px !important;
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

@st.cache_resource
def musteriler_sayfasi_getir():
    try:
        return sh.worksheet("musteriler")
    except Exception:
        ws = sh.add_worksheet(title="musteriler", rows=500, cols=3)
        ws.append_row(["firma_adi", "not"], value_input_option="USER_ENTERED")
        return ws

ws_musteriler = musteriler_sayfasi_getir()

def pdf_drive_kaydet(pdf_bytes, dosya_adi):
    """PDF çeki listesini Google Drive'da 'Haccar_Ceki_Listeleri' klasörüne kaydeder."""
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
        "toplar": (ws_toplar, ["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]),
        "sevkiyat": (ws_sevkiyat, ["id", "fis_no", "tarih", "firma", "renk_no", "metre", "kg"]),
        "musteriler": (ws_musteriler, ["firma_adi", "not"]),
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
                    df = pd.DataFrame(tum_satirlar[1:], columns=basliklar)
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
    """1001'den başlayarak sıradaki boş fiş numarasını üretir."""
    en_yuksek = 1000
    if not df_sevkiyat.empty and "fis_no" in df_sevkiyat.columns:
        for val in df_sevkiyat["fis_no"].dropna().astype(str):
            temiz = val.strip()
            if temiz.isdigit():
                num = int(temiz)
                if num > en_yuksek:
                    en_yuksek = num
    return str(en_yuksek + 1)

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

def musteri_secici_bileseni(df_musteriler, df_sevkiyat, key_prefix, etiket="Müşteri / Firma Seçin"):
    kayitli = df_musteriler["firma_adi"].dropna().astype(str).str.strip().tolist() if not df_musteriler.empty else []
    gecmis = df_sevkiyat["firma"].dropna().astype(str).str.strip().tolist() if not df_sevkiyat.empty else []
    tum_firmalar = sorted(list({f for f in (kayitli + gecmis) if f != ""}))

    secenekler = [""] + tum_firmalar + ["➕ Yeni Müşteri Yaz..."]
    secim = st.selectbox(
        etiket,
        options=secenekler,
        index=0,
        placeholder="Müşteri adının ilk 2 harfini yazın...",
        key=f"{key_prefix}_select"
    )
    if secim == "➕ Yeni Müşteri Yaz...":
        yeni_ad = st.text_input("Yeni Müşteri / Firma Adı", key=f"{key_prefix}_yeni").strip()
        return yeni_ad, True
    return secim.strip(), False

# --- 3. SADE TASARIMLI, DİNAMİK YAZI BOYUTLU & SABİT LOGOLU PDF OLUŞTURUCU ---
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
    """Uygulama dizinindeki logo dosyasını PIL ile RGB JPEG olarak hazırlar (önbellek kilidi olmadan)."""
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
        # Büyük/küçük harf farkı varsa yakala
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

def sigan_hucre_yaz(pdf, font_adi, genislik, yukseklik, metin, hiza="L", border=0, baz_boyut=6.8, min_boyut=3.6):
    """Metin hücre genişliğinden büyükse kesmek yerine yazı boyutunu tam sığacak kadar küçültür."""
    s = str(metin)
    boyut = baz_boyut
    pdf.set_font(font_adi, "", boyut)
    hedef_genislik = genislik - 0.8
    while boyut > min_boyut and pdf.get_string_width(s) > hedef_genislik:
        boyut -= 0.25
        pdf.set_font(font_adi, "", boyut)
    pdf.cell(genislik, yukseklik, s, border=border, align=hiza)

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

    # 3 Sade Sütun Bloğu (Sol: 6mm, Orta: 74mm, Sağ: 142mm)
    # Her blok 62mm genişliğinde ve kendi içinde 5 kolona ayrılır:
    # 1. No (5.5mm) | 2. Kalite (16.5mm) | 3. Renk (20.0mm) | 4. Mt (10.5mm) | 5. Kg (9.5mm) = 62.0mm
    blok_x_koordinatlari = [6.0, 74.0, 142.0]
    kolon_genislikleri = [5.5, 16.5, 20.0, 10.5, 9.5]
    kolon_basliklari = ["No", "Kalite", "Renk", "Mt", "Kg"]
    kolon_hizalari = ["C", "L", "L", "R", "R"]
    satir_yuksekligi = 5.7
    baslik_yuksekligi = 6.2
    blok_satir_kapasitesi = 25  # Önce 1-25 Sol, sonra 26-50 Orta, sonra 51-75 Sağ

    def blok_basligi_ciz(x_pos, y_pos):
        pdf.set_xy(x_pos, y_pos)
        pdf.set_draw_color(120, 120, 120)
        pdf.set_font(font_adi, "B", 6.8)
        for i in range(5):
            pdf.cell(kolon_genislikleri[i], baslik_yuksekligi, tr_temizle(kolon_basliklari[i]), border="TB", align=kolon_hizalari[i])

    kayitlar = []
    for idx, (_, row) in enumerate(kalemler_df.iterrows(), start=1):
        kalite_str = str(row["Kalite Adı"]).strip()
        renk_kodu = str(row["Renk No"]).strip()
        renk_adi = str(row.get("Renk Adı", "")).strip()
        renk_tam = f"{renk_kodu} {renk_adi}".strip() if renk_adi else renk_kodu

        kayitlar.append((
            str(idx),
            kalite_str,
            renk_tam,
            f"{float(row['Metre (mt)']):.2f}",
            f"{float(row['Kilo (kg)']):.2f}"
        ))

    toplam_top = len(kayitlar)
    sayfa_basi_kapasite = blok_satir_kapasitesi * 3  # 75 top / sayfa
    tablo_ust_y = 35.0

    for sayfa_baslangic in range(0, max(toplam_top, 1), sayfa_basi_kapasite):
        if sayfa_baslangic > 0:
            pdf.add_page()
            antet_ciz()

        sayfa_dilimi = kayitlar[sayfa_baslangic: sayfa_baslangic + sayfa_basi_kapasite]
        dilim_adedi = len(sayfa_dilimi)

        gereken_blok = max(1, min(3, (dilim_adedi + blok_satir_kapasitesi - 1) // blok_satir_kapasitesi))
        for b_idx in range(gereken_blok):
            blok_basligi_ciz(blok_x_koordinatlari[b_idx], tablo_ust_y)

        pdf.set_draw_color(228, 228, 228)
        max_satir_bu_sayfada = 0

        for i, item in enumerate(sayfa_dilimi):
            blok_no = i // blok_satir_kapasitesi      # 0..24 -> Sol, 25..49 -> Orta, 50..74 -> Sağ
            satir_no = i % blok_satir_kapasitesi
            if satir_no + 1 > max_satir_bu_sayfada:
                max_satir_bu_sayfada = satir_no + 1

            x_cur = blok_x_koordinatlari[blok_no]
            y_cur = tablo_ust_y + baslik_yuksekligi + (satir_no * satir_yuksekligi)

            pdf.set_xy(x_cur, y_cur)
            for k_idx in range(5):
                hucre_metni = tr_temizle(item[k_idx])
                sigan_hucre_yaz(
                    pdf,
                    font_adi=font_adi,
                    genislik=kolon_genislikleri[k_idx],
                    yukseklik=satir_yuksekligi,
                    metin=hucre_metni,
                    hiza=kolon_hizalari[k_idx],
                    border="B",
                    baz_boyut=6.6,
                    min_boyut=3.5
                )

        son_y = tablo_ust_y + baslik_yuksekligi + (max_satir_bu_sayfada * satir_yuksekligi) + 5

    # Alt Kumaş Toplamı ve Genel Toplam Alanı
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

# --- 4. GEMINI AI İLE FOTOĞRAFTAN FİŞ OKUMA ---
def fisi_yapay_zeka_ile_oku(image_bytes):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    img = Image.open(io.BytesIO(image_bytes))
    prompt = """
    Bu bir boyahane / fason kumaş çeki listesi fotoğrafıdır. Fotoğraf yan veya ters çekilmiş olabilir, önce metni doğru yöne çevirerek dikkatlice oku.
    Sadece aşağıdaki JSON formatında yanıt ver, başka açıklama yazma:
    {
      "boyahane": "Fişi kesen boyahane veya fason firma adı (NOT: 'HACCAR TEKSTİL' malın sahibi/müşteridir, onu boyahane olarak YAZMA! Başlıkta başka boyahane adı okunmuyorsa 'Fason Boyahane' yaz)",
      "kumas_cinsi": "Fişte yazan kumaş cinsi / kalitesi",
      "boyahane_renk_kodu": "Fişte yazan renk-varyant adı ve kodu",
      "toplar": [
        {"metre": 68.10, "kg": 20.80}
      ]
    }
    ÇOK ÖNEMLİ KURALLAR:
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
    for t in veri.get("toplar", []):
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

st.title("🧵 Haccar Tekstil | Stok & Sevkiyat")

if "basari_mesaji" in st.session_state:
    st.success(st.session_state["basari_mesaji"])
    st.toast(st.session_state["basari_mesaji"], icon="✅")
    del st.session_state["basari_mesaji"]

tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
    "📸 Boyahane Fişi Yükle",
    "📦 Stok Yönetimi",
    "🚚 Sevkiyat Yap",
    "📄 Çeki Listesi",
    "🔗 Renk Eşleştirme",
    "📊 Özet, Kartela & Müşteriler"
])

# === SEKME 1: BOYAHANE FİŞİ YÜKLE ===
with tab1:
    st.subheader("Fotoğraftan Çeki Listesi İçeri Al")
    yuklenen_foto = st.file_uploader("Boyahane çeki listesi fotoğrafını çek veya seç", type=["jpg", "jpeg", "png", "webp"])
    
    if yuklenen_foto is not None:
        if st.button("🔍 Fotoğrafı Oku ve Tabloya Çıkar", type="primary"):
            with st.spinner("Yapay zeka fişteki metre ve kiloları okuyor..."):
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

        toplar_edit = st.data_editor(
            pd.DataFrame(fis.get("toplar", [])),
            num_rows="dynamic",
            use_container_width=True,
            column_config={
                "metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", step=0.1),
                "kg": st.column_config.NumberColumn("Kilo (kg)", format="%.2f", step=0.1),
            }
        )
        toplam_mt = pd.to_numeric(toplar_edit["metre"], errors="coerce").fillna(0).sum()
        toplam_kg = pd.to_numeric(toplar_edit["kg"], errors="coerce").fillna(0).sum()
        st.write(f"**Toplam:** {len(toplar_edit)} Top  |  **{toplam_mt:.2f} mt**  |  **{toplam_kg:.2f} kg**")

        st.markdown("---")
        islem_yonu = st.radio(
            "Bu mallar nereye gidecek?",
            ["📦 Depoya Al", "🚚 Doğrudan Müşteriye Sevk Et (Depoya Girmeden)"],
            horizontal=True
        )

        direkt_firma = ""
        yeni_musteri_mi = False
        direkt_fis_no = ""
        if islem_yonu.startswith("🚚"):
            dc1, dc2 = st.columns(2)
            with dc1:
                direkt_firma, yeni_musteri_mi = musteri_secici_bileseni(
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
                    if df_kartela.empty or secili_renk_no not in df_kartela["renk_no"].astype(str).values:
                        ws_kartela.append_row([secili_renk_no, yeni_k_ad, yeni_r_ad], value_input_option="USER_ENTERED")
                    if eslesen.empty:
                        ws_eslestirme.append_row([b_ad, b_kod, secili_renk_no], value_input_option="USER_ENTERED")
                    if islem_yonu.startswith("🚚") and yeni_musteri_mi and direkt_firma:
                        mevcut_m = df_musteriler["firma_adi"].astype(str).str.strip().tolist() if not df_musteriler.empty else []
                        if direkt_firma not in mevcut_m:
                            ws_musteriler.append_row([direkt_firma, ""], value_input_option="USER_ENTERED")

                    son_id = int(pd.to_numeric(df_toplar["id"]).max()) if not df_toplar.empty else 0
                    son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                    tarih = datetime.now().strftime("%d.%m.%Y")

                    yeni_top_satirlari = []
                    yeni_svk_satirlari = []
                    eklenen_sayisi = 0
                    durum_metni = "Sevk Edildi" if islem_yonu.startswith("🚚") else "Depoda"

                    for _, r in toplar_edit.iterrows():
                        mt_val = sayi_temizle(r["metre"])
                        kg_val = sayi_temizle(r["kg"])
                        if mt_val > 0:
                            son_id += 1
                            eklenen_sayisi += 1
                            yeni_top_satirlari.append([son_id, secili_renk_no, b_ad, b_kod, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), durum_metni])
                            if islem_yonu.startswith("🚚"):
                                son_svk_id += 1
                                yeni_svk_satirlari.append([son_svk_id, direkt_fis_no.strip(), tarih, direkt_firma, secili_renk_no, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val)])

                    ws_toplar.append_rows(yeni_top_satirlari, value_input_option="USER_ENTERED")
                    if yeni_svk_satirlari:
                        ws_sevkiyat.append_rows(yeni_svk_satirlari, value_input_option="USER_ENTERED")

                onbellegi_temizle()
                del st.session_state["okunan_fis"]
                if islem_yonu.startswith("🚚"):
                    st.session_state["basari_mesaji"] = f"🚚 {eklenen_sayisi} Top ({toplam_mt:.2f} mt) doğrudan '{direkt_firma}' firmasına (Fiş No: {direkt_fis_no.strip()}) sevk edildi!"
                else:
                    st.session_state["basari_mesaji"] = f"✅ Başarıyla stoğa aktarıldı! ({eklenen_sayisi} Top | {toplam_mt:.2f} mt | {toplam_kg:.2f} kg)"
                st.rerun()

# === SEKME 2: STOK YÖNETİMİ ===
with tab2:
    st.subheader("Kalite Bazlı Top Listesi ve Manuel Düzenleme")

    with st.expander("➕ Manuel Yeni Top Ekle"):
        if df_kartela.empty:
            st.warning("Önce 'Özet, Kartela & Müşteriler' sekmesinden en az bir kartela kartı oluşturun.")
        else:
            mc1, mc2, mc3, mc4, mc5 = st.columns([2, 1.5, 1, 1, 1])
            kartela_secenekleri = df_kartela["renk_no"].astype(str) + " | " + df_kartela["kalite_ad"] + " (" + df_kartela["renk_adi"] + ")"
            with mc1:
                m_kartela = st.selectbox("Kalite & Renk Seç", kartela_secenekleri, key="manuel_k")
            with mc2:
                m_boyahane = st.text_input("Boyahane / Kaynak", value="Manuel Giriş", key="manuel_b")
            with mc3:
                m_mt = st.number_input("Metre (mt)", min_value=0.0, step=0.5, format="%.2f", key="manuel_mt")
            with mc4:
                m_kg = st.number_input("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f", key="manuel_kg")
            with mc5:
                st.write("")
                st.write("")
                if st.button("Topu Ekle", type="primary", use_container_width=True):
                    if m_mt <= 0:
                        st.error("Metre 0'dan büyük olmalı.")
                    else:
                        sec_r = m_kartela.split(" | ")[0].strip()
                        yeni_id = int(pd.to_numeric(df_toplar["id"]).max()) + 1 if not df_toplar.empty else 1
                        ws_toplar.append_row([yeni_id, sec_r, m_boyahane.strip(), "-", tr_sayi_yaz(m_mt), tr_sayi_yaz(m_kg), "Depoda"], value_input_option="USER_ENTERED")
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

        st.caption("💡 Hücrelere çift tıklayarak değerleri düzenleyebilir, satır başındaki kutucuğu seçip **Delete** tuşuyla top silebilir veya en alttaki **+** satırından yeni top ekleyebilirsiniz.")

        duzenlenecek_kolonlar = ["id", "kalite_ad", "renk_no", "renk_adi", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]
        duzenlenen = st.data_editor(
            gorunen_df[duzenlenecek_kolonlar],
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            disabled=["id", "kalite_ad", "renk_adi"],
            column_config={
                "id": st.column_config.NumberColumn("Top ID", format="%d"),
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
                diger_satirlar = df_tam[~maske][["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]].copy()

                guncel_parca = duzenlenen[["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]].copy()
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

                satirlar_listesi = [["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]]
                for _, r in birlesik.iterrows():
                    satirlar_listesi.append([
                        int(r["id"]),
                        str(r["renk_no"]).strip(),
                        str(r["boyahane"] if pd.notna(r["boyahane"]) else "").strip(),
                        str(r["boyahane_kodu"] if pd.notna(r["boyahane_kodu"]) else "").strip(),
                        tr_sayi_yaz(r["metre"]),
                        tr_sayi_yaz(r["kg"]),
                        str(r["durum"]).strip()
                    ])

                ws_toplar.clear()
                ws_toplar.update("A1", satirlar_listesi, value_input_option="USER_ENTERED")
            onbellegi_temizle()
            st.session_state["basari_mesaji"] = "✅ Stok tablosundaki tüm değişiklikler başarıyla kaydedildi!"
            st.rerun()

# === SEKME 3: SEVKİYAT YAP ===
with tab3:
    st.subheader("Müşteriye Sevkiyat Çıkışı")
    if df_toplar.empty:
        st.info("Depoda stok bulunmuyor.")
    else:
        df_toplar["metre"] = df_toplar["metre"].apply(sayi_temizle)
        df_toplar["kg"] = df_toplar["kg"].apply(sayi_temizle)
        depoda = df_toplar[df_toplar["durum"] == "Depoda"].copy()
        depoda["renk_no"] = depoda["renk_no"].astype(str)
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
        depoda = depoda.merge(df_kartela, on="renk_no", how="left")
        depoda["kalite_ad"] = depoda["kalite_ad"].fillna("Tanımsız Kalite")
        depoda["renk_adi"] = depoda["renk_adi"].fillna("")

        if depoda.empty:
            st.warning("Depoda sevk edilecek top kalmadı.")
        else:
            c1, c2 = st.columns(2)
            with c1:
                firma, yeni_svk_musteri = musteri_secici_bileseni(
                    df_musteriler, df_sevkiyat, key_prefix="svk", etiket="1. Müşteri / Firma (İlk 2 harfi yazın)"
                )
            with c2:
                fis_no = st.text_input("Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="svk_fis_no")

            sc1, sc2 = st.columns(2)
            with sc1:
                mevcut_kaliteler = sorted(depoda["kalite_ad"].unique().tolist())
                sec_svk_kalite = st.selectbox("2. Kalite Adı Seçin", mevcut_kaliteler)
            with sc2:
                kalite_stok = depoda[depoda["kalite_ad"] == sec_svk_kalite].copy()
                kalite_stok["renk_secenek"] = kalite_stok["renk_no"] + (" (" + kalite_stok["renk_adi"] + ")").where(kalite_stok["renk_adi"] != "", "")
                renk_secenekleri = ["Tümü"] + sorted(kalite_stok["renk_secenek"].unique().tolist())
                sec_svk_renk = st.selectbox("3. Renk No Seçin", renk_secenekleri)

            if sec_svk_renk != "Tümü":
                sec_renk_kodu = sec_svk_renk.split(" (")[0].strip()
                filtrelenmis_stok = kalite_stok[kalite_stok["renk_no"] == sec_renk_kodu].copy()
            else:
                filtrelenmis_stok = kalite_stok.copy()

            st.markdown("#### 4. Sevk Edilecek Topları Tablodan İşaretleyin")
            tumunu_sec = st.checkbox("Listelenen tüm topları seç", key="svk_tumunu_sec")

            secim_tablosu = pd.DataFrame({
                "Seç": [tumunu_sec] * len(filtrelenmis_stok),
                "Top ID": pd.to_numeric(filtrelenmis_stok["id"]).astype(int).values,
                "Renk No": filtrelenmis_stok["renk_no"].values,
                "Metre (mt)": filtrelenmis_stok["metre"].values,
                "Kilo (kg)": filtrelenmis_stok["kg"].values,
                "Boyahane": filtrelenmis_stok["boyahane"].values,
            })

            duzenlenen_secim = st.data_editor(
                secim_tablosu,
                use_container_width=True,
                hide_index=True,
                disabled=["Top ID", "Renk No", "Metre (mt)", "Kilo (kg)", "Boyahane"],
                column_config={
                    "Seç": st.column_config.CheckboxColumn("Seç", default=False, width="small"),
                    "Top ID": st.column_config.NumberColumn("ID", format="%d", width="small"),
                    "Renk No": st.column_config.TextColumn("Renk", width="small"),
                    "Metre (mt)": st.column_config.NumberColumn("Metre", format="%.2f", width="small"),
                    "Kilo (kg)": st.column_config.NumberColumn("Kilo", format="%.2f", width="small"),
                    "Boyahane": st.column_config.TextColumn("Kaynak", width="medium"),
                },
                key=f"svk_tablo_{sec_svk_kalite}_{sec_svk_renk}_{tumunu_sec}"
            )

            secili_satirlar = duzenlenen_secim[duzenlenen_secim["Seç"] == True]
            secili_idler = [str(x) for x in secili_satirlar["Top ID"].tolist()]

            if not secili_satirlar.empty:
                st.success(f"🛒 **Seçilen:** {len(secili_satirlar)} Top  |  **{secili_satirlar['Metre (mt)'].sum():.2f} mt**  |  **{secili_satirlar['Kilo (kg)'].sum():.2f} kg**")
            else:
                st.caption("Sevk etmek istediğiniz topların solundaki **Seç** kutusuna dokunun.")

            parca_kesim = st.checkbox("Tek toptan parça kesilecek")
            kesilecek_mt = 0.0
            if parca_kesim and len(secili_satirlar) == 1:
                tek_mt = float(secili_satirlar.iloc[0]["Metre (mt)"])
                kesilecek_mt = st.number_input("Kesilecek Metre", min_value=0.1, max_value=tek_mt, step=1.0)

            if st.button("🚚 Sevkiyatı Onayla", type="primary", use_container_width=True):
                if not firma or not secili_idler:
                    st.error("Müşteri seçimi ve en az 1 top işaretlemesi zorunludur.")
                else:
                    with st.spinner("Sevkiyat işleniyor..."):
                        if yeni_svk_musteri and firma:
                            mevcut_m = df_musteriler["firma_adi"].astype(str).str.strip().tolist() if not df_musteriler.empty else []
                            if firma not in mevcut_m:
                                ws_musteriler.append_row([firma, ""], value_input_option="USER_ENTERED")

                        tarih = datetime.now().strftime("%d.%m.%Y")
                        son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                        svk_rows = []
                        guncellenecek_hucreler = []
                        tum_idler = ws_toplar.col_values(1)

                        for hedef_id in secili_idler:
                            satir = filtrelenmis_stok[filtrelenmis_stok["id"].astype(str).str.strip() == hedef_id].iloc[0]
                            satir_no = tum_idler.index(hedef_id) + 1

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
                            svk_rows.append([son_svk_id, fis_no.strip(), tarih, firma, satir["renk_no"], tr_sayi_yaz(svk_mt), tr_sayi_yaz(svk_kg)])

                        if guncellenecek_hucreler:
                            ws_toplar.update_cells(guncellenecek_hucreler, value_input_option="USER_ENTERED")
                        ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ Sevkiyat (Fiş No: {fis_no.strip()} → {firma}) tamamlandı! 'Çeki Listesi' sekmesinden ön izleyebilir, kaydedebilir veya paylaşabilirsiniz."
                    st.rerun()

# === SEKME 4: ÇEKİ LİSTESİ ===
with tab4:
    st.subheader("Müşteri Çeki Listeleri")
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
            "🔍 Çeki Listesi Ara (Müşteri adı, kumaş kalitesi, renk no veya fiş no yazın)",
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

            st.markdown("---")
            st.markdown(f"### 📋 Seçili Çeki Listesi: **{sec_fis_no}** — {firma_adi_secili} ({tarih_secili})")

            detay = svk_tam[svk_tam["fis_no"] == sec_fis_no]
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
            ozet_satirlari_metin = []
            for _, g in ozet_grup.iterrows():
                satir_txt = f"• {g['Kalite Adı']}: {int(g['Top'])} Top | {g['Toplam_Mt']:.2f} mt | {g['Toplam_Kg']:.2f} kg"
                ozet_satirlari_metin.append(satir_txt)
                st.write(f"• **{g['Kalite Adı']}:** {int(g['Top'])} Top | **{g['Toplam_Mt']:.2f} mt** | {g['Toplam_Kg']:.2f} kg")

            pdf_bytes = pdf_olustur(ceki_df, sec_fis_no, firma_adi_secili, tarih_secili)
            guvenli_firma = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma_adi_secili]).strip()
            dosya_adi_pdf = f"Ceki_Listesi_{sec_fis_no}_{guvenli_firma}.pdf"

            if "onizleme_acik" not in st.session_state:
                st.session_state["onizleme_acik"] = False

            st.markdown("#### Çeki Listesi İşlemleri")
            b1, b2, b3, b4 = st.columns(4)

            with b1:
                if st.button("👁️ Ön İzleme", use_container_width=True, key="btn_onizleme"):
                    st.session_state["onizleme_acik"] = not st.session_state["onizleme_acik"]

            with b2:
                if st.button("💾 Kaydet", use_container_width=True, key="btn_kaydet"):
                    with st.spinner("Google Drive'a kaydediliyor..."):
                        try:
                            pdf_drive_kaydet(pdf_bytes, dosya_adi_pdf)
                            st.session_state["kayit_sonucu"] = f"✅ Google Drive → **Haccar_Ceki_Listeleri/{dosya_adi_pdf}** olarak kaydedildi!"
                        except Exception as e:
                            st.session_state["kayit_sonucu"] = f"⚠️ Drive kayıt hatası: {e}"

            with b3:
                st.download_button(
                    label="📥 İndir",
                    data=pdf_bytes,
                    file_name=dosya_adi_pdf,
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True,
                    key="btn_indir"
                )

            with b4:
                b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
                paylasim_ozeti = (
                    f"Haccar Tekstil Çeki Listesi\\n"
                    f"Fiş No: {sec_fis_no}\\n"
                    f"Müşteri: {firma_adi_secili}\\n"
                    f"Tarih: {tarih_secili}\\n"
                    + "\\n".join(ozet_satirlari_metin)
                    + f"\\nGenel Toplam: {len(ceki_df)} Top | {ceki_df['Metre (mt)'].sum():.2f} mt | {ceki_df['Kilo (kg)'].sum():.2f} kg"
                )
                paylas_html = f"""
                <div style="margin:0; padding:0;">
                    <button id="shareBtn" style="
                        width: 100%;
                        min-height: 46px;
                        background-color: #25D366;
                        color: white;
                        border: none;
                        border-radius: 8px;
                        font-size: 15px;
                        font-weight: 600;
                        cursor: pointer;
                        font-family: sans-serif;
                    ">📤 Paylaş</button>
                </div>
                <script>
                document.getElementById('shareBtn').addEventListener('click', async () => {{
                    try {{
                        const byteChars = atob('{b64_pdf}');
                        const byteNumbers = new Array(byteChars.length);
                        for (let i = 0; i < byteChars.length; i++) {{
                            byteNumbers[i] = byteChars.charCodeAt(i);
                        }}
                        const byteArray = new Uint8Array(byteNumbers);
                        const file = new File([byteArray], '{dosya_adi_pdf}', {{ type: 'application/pdf' }});

                        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
                            await navigator.share({{
                                title: 'Çeki Listesi - {firma_adi_secili}',
                                text: '{paylasim_ozeti}',
                                files: [file]
                            }});
                        }} else {{
                            const waUrl = 'https://wa.me/?text=' + encodeURIComponent('{paylasim_ozeti}');
                            window.open(waUrl, '_blank');
                        }}
                    }} catch (err) {{
                        if (err.name !== 'AbortError') {{
                            const waUrl = 'https://wa.me/?text=' + encodeURIComponent('{paylasim_ozeti}');
                            window.open(waUrl, '_blank');
                        }}
                    }}
                }});
                </script>
                """
                components.html(paylas_html, height=54)

            if "kayit_sonucu" in st.session_state:
                st.info(st.session_state["kayit_sonucu"])
                del st.session_state["kayit_sonucu"]

            if st.session_state["onizleme_acik"]:
                st.markdown("#### 📄 PDF Ön İzleme")
                b64_preview = base64.b64encode(pdf_bytes).decode("utf-8")
                pdf_gosterici = f'<iframe src="data:application/pdf;base64,{b64_preview}" width="100%" height="650px" style="border: 1px solid #ddd; border-radius: 8px;"></iframe>'
                st.markdown(pdf_gosterici, unsafe_allow_html=True)

# === SEKME 5: RENK EŞLEŞTİRME ===
with tab5:
    st.subheader("Boyahane → Kartela Renk Eşleştirme Havuzu")
    st.dataframe(df_eslestirme, use_container_width=True, hide_index=True)

# === SEKME 6: ÖZET, KARTELA & MÜŞTERİLER ===
with tab6:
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
    st.subheader("👥 Müşteri Listesi İçeri Al & Yönet")
    mc1, mc2 = st.columns([1.2, 1])

    with mc1:
        st.markdown("**Toplu Müşteri Ekle (Kopyala-Yapıştır veya Dosya Yükle)**")
        toplu_metin = st.text_area(
            "Her satıra bir müşteri adı gelecek şekilde yapıştırın:",
            placeholder="Örn:\nİpekyol Giyim\nRoman Mağazacılık\nAdil Işık\nVakko Tekstil",
            height=140
        )
        musteri_dosya = st.file_uploader("Veya Excel / CSV dosyası yükleyin (İlk sütun müşteri adı olmalı)", type=["xlsx", "xls", "csv"])

        if st.button("📥 Müşterileri İçeri Al", type="primary"):
            yeni_isimler = []
            if toplu_metin.strip():
                yeni_isimler.extend([satir.strip() for satir in toplu_metin.splitlines() if satir.strip()])

            if musteri_dosya is not None:
                try:
                    if musteri_dosya.name.endswith(".csv"):
                        yuklenen_df = pd.read_csv(musteri_dosya)
                    else:
                        yuklenen_df = pd.read_excel(musteri_dosya)
                    if not yuklenen_df.empty:
                        ilk_kolon = yuklenen_df.iloc[:, 0].dropna().astype(str).str.strip().tolist()
                        yeni_isimler.extend([x for x in ilk_kolon if x != ""])
                except Exception as e:
                    st.error(f"Dosya okunurken hata oluştu: {e}")

            if not yeni_isimler:
                st.warning("İçeri alınacak müşteri adı girmediniz.")
            else:
                mevcut_set = set(df_musteriler["firma_adi"].dropna().astype(str).str.strip().tolist()) if not df_musteriler.empty else set()
                eklenecek_satirlar = []
                for isim in yeni_isimler:
                    if isim not in mevcut_set:
                        mevcut_set.add(isim)
                        eklenecek_satirlar.append([isim, ""])

                if eklenecek_satirlar:
                    ws_musteriler.append_rows(eklenecek_satirlar, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ {len(eklenecek_satirlar)} yeni müşteri başarıyla listeye eklendi!"
                    st.rerun()
                else:
                    st.info("Yazdığınız tüm müşteriler zaten sistemde kayıtlı.")

    with mc2:
        st.markdown("**Kayıtlı Müşteri Havuzu**")
        if df_musteriler.empty:
            st.info("Henüz kayıtlı müşteri yok. Sol taraftan toplu olarak ekleyebilirsiniz.")
        else:
            st.dataframe(df_musteriler[["firma_adi"]].rename(columns={"firma_adi": "Müşteri / Firma Adı"}), use_container_width=True, hide_index=True, height=260)
