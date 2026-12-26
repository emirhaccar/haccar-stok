import streamlit as st
import pandas as pd
from datetime import datetime
import io
import json
import os
import time
import urllib.request
from PIL import Image
from fpdf import FPDF
import gspread
from google.oauth2.service_account import Credentials
from google import genai
from google.genai import types

st.set_page_config(page_title="Haccar Tekstil | Stok & Sevkiyat", layout="wide")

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

# --- 2. GOOGLE SHEETS BAĞLANTISI & KOTA KORUMALI VERİ ÇEKME ---
@st.cache_resource
def baglan_gsheets():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    client = gspread.authorize(creds)
    return client.open("Isletme_Stok_DB")

sh = baglan_gsheets()
ws_kartela = sh.worksheet("kartela")
ws_eslestirme = sh.worksheet("eslestirme")
ws_toplar = sh.worksheet("toplar")
ws_sevkiyat = sh.worksheet("sevkiyatlar")

@st.cache_data(ttl=30, show_spinner=False)
def tum_verileri_yukle():
    """Tüm sayfaları önbellekli ve kota korumalı şekilde tek seferde çeker."""
    sayfalar = {
        "kartela": (ws_kartela, ["renk_no", "kalite_ad", "renk_adi"]),
        "eslestirme": (ws_eslestirme, ["boyahane", "boyahane_kodu", "renk_no"]),
        "toplar": (ws_toplar, ["id", "renk_no", "boyahane", "boyahane_kodu", "metre", "kg", "durum"]),
        "sevkiyat": (ws_sevkiyat, ["id", "fis_no", "tarih", "firma", "renk_no", "metre", "kg"]),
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

def ocr_sayi_duzelt(val, max_makul=250.0):
    num = sayi_temizle(val)
    if num >= max_makul:
        num = round(num / 100.0, 2)
    return num

# --- 3. TÜRKÇE KARAKTER DESTEKLİ & LOGOLU PDF OLUŞTURUCU ---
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

def sabit_logo_bul():
    """GitHub deposundaki logo.png / logo.jpg dosyasını otomatik bulur."""
    for dosya_adi in ["logo.png", "logo.jpg", "logo.jpeg", "LOGO.png", "LOGO.jpg"]:
        if os.path.exists(dosya_adi):
            with open(dosya_adi, "rb") as f:
                return f.read()
    return None

def pdf_olustur(kalemler_df, fis_no, firma, tarih, logo_bytes=None):
    font_path = font_hazirla()
    pdf = FPDF()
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

    # Önce manuel yüklenen logoya bak, yoksa repodaki sabit logoyu kullan
    aktif_logo = logo_bytes if logo_bytes is not None else sabit_logo_bul()

    if aktif_logo is not None:
        img_stream = io.BytesIO(aktif_logo)
        pdf.image(img_stream, x=10, y=10, w=48)
        pdf.set_y(12)
    else:
        pdf.set_y(15)

    # Sağ üst başlık ve fiş bilgileri
    pdf.set_font(font_adi, "B", 15)
    pdf.cell(0, 9, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")
    pdf.set_font(font_adi, "", 10)
    pdf.cell(0, 6, tr_temizle(f"Fiş No: {fis_no}"), ln=True, align="R")
    pdf.cell(0, 6, tr_temizle(f"Tarih: {tarih}"), ln=True, align="R")

    # Logonun altına temiz geçiş yap
    if aktif_logo is not None and pdf.get_y() < 38:
        pdf.set_y(38)
    else:
        pdf.ln(5)

    pdf.set_font(font_adi, "B", 11)
    pdf.cell(0, 8, tr_temizle(f"Müşteri / Firma: {firma}"), ln=True)
    pdf.ln(3)

    pdf.set_fill_color(240, 240, 240)
    pdf.set_font(font_adi, "B", 10)
    basliklar = ["Kalite Adı", "Renk No", "Metre (mt)", "Kilo (kg)"]
    genislikler = [70, 50, 35, 35]
    hizalar = ["L", "C", "R", "R"]

    for i in range(4):
        pdf.cell(genislikler[i], 9, tr_temizle(basliklar[i]), border=1, align=hizalar[i], fill=True)
    pdf.ln()

    pdf.set_font(font_adi, "", 10)
    for _, row in kalemler_df.iterrows():
        pdf.cell(70, 8, tr_temizle(row["Kalite Adı"]), border=1, align="L")
        pdf.cell(50, 8, tr_temizle(row["Renk No"]), border=1, align="C")
        pdf.cell(35, 8, f"{float(row['Metre (mt)']):.2f}", border=1, align="R")
        pdf.cell(35, 8, f"{float(row['Kilo (kg)']):.2f}", border=1, align="R")
        pdf.ln()

    pdf.ln(6)
    pdf.set_font(font_adi, "B", 11)
    pdf.cell(0, 8, tr_temizle("Kumaş Toplamı"), ln=True)
    pdf.set_font(font_adi, "", 10)

    grup = kalemler_df.groupby("Kalite Adı", as_index=False).agg(
        Top_Sayisi=("Metre (mt)", "count"),
        Toplam_Mt=("Metre (mt)", "sum"),
        Toplam_Kg=("Kilo (kg)", "sum")
    )
    for _, g in grup.iterrows():
        satir_metni = f"- {g['Kalite Adı']}:  {int(g['Top_Sayisi'])} Top  |  {g['Toplam_Mt']:.2f} mt  |  {g['Toplam_Kg']:.2f} kg"
        pdf.cell(0, 7, tr_temizle(satir_metni), ln=True)

    pdf.ln(3)
    pdf.set_font(font_adi, "B", 11)
    genel_top = len(kalemler_df)
    genel_mt = kalemler_df["Metre (mt)"].sum()
    genel_kg = kalemler_df["Kilo (kg)"].sum()
    pdf.cell(0, 9, tr_temizle(f"GENEL TOPLAM:  {genel_top} Top  |  {genel_mt:.2f} mt  |  {genel_kg:.2f} kg"), border="T", ln=True, align="R")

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
    "📊 Özet & Kartela"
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
        direkt_fis_no = ""
        if islem_yonu.startswith("🚚"):
            dc1, dc2 = st.columns(2)
            with dc1:
                gecmis_firmalar = sorted([f for f in df_sevkiyat["firma"].unique().tolist() if str(f).strip() != ""]) if not df_sevkiyat.empty else []
                if gecmis_firmalar:
                    firma_secim = st.selectbox("Kayıtlı Müşterilerden Seç (veya alttan yeni yaz)", ["+ Yeni Müşteri Yaz"] + gecmis_firmalar)
                    if firma_secim == "+ Yeni Müşteri Yaz":
                        direkt_firma = st.text_input("Müşteri / Firma Adı")
                    else:
                        direkt_firma = firma_secim
                else:
                    direkt_firma = st.text_input("Müşteri / Firma Adı")
            with dc2:
                direkt_fis_no = st.text_input("Sevkiyat Fiş No", value=f"SVK-{datetime.now().strftime('%y%m%d-%H%M')}", key="direkt_fis")

        buton_etiketi = "🚚 Onayla ve Doğrudan Müşteriye Sevk Et" if islem_yonu.startswith("🚚") else "✅ Onayla ve Stoğa Aktar"
        if st.button(buton_etiketi, type="primary", use_container_width=True):
            if not secili_renk_no:
                st.error("Lütfen bir Kartela Renk No belirleyin.")
            elif islem_yonu.startswith("🚚") and not direkt_firma.strip():
                st.error("Doğrudan sevkiyat için Müşteri / Firma Adı girmelisiniz.")
            else:
                with st.spinner("Google Sheets'e işleniyor..."):
                    if df_kartela.empty or secili_renk_no not in df_kartela["renk_no"].astype(str).values:
                        ws_kartela.append_row([secili_renk_no, yeni_k_ad, yeni_r_ad], value_input_option="USER_ENTERED")
                    if eslesen.empty:
                        ws_eslestirme.append_row([b_ad, b_kod, secili_renk_no], value_input_option="USER_ENTERED")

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
                                yeni_svk_satirlari.append([son_svk_id, direkt_fis_no.strip(), tarih, direkt_firma.strip(), secili_renk_no, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val)])

                    ws_toplar.append_rows(yeni_top_satirlari, value_input_option="USER_ENTERED")
                    if yeni_svk_satirlari:
                        ws_sevkiyat.append_rows(yeni_svk_satirlari, value_input_option="USER_ENTERED")

                onbellegi_temizle()
                del st.session_state["okunan_fis"]
                if islem_yonu.startswith("🚚"):
                    st.session_state["basari_mesaji"] = f"🚚 {eklenen_sayisi} Top ({toplam_mt:.2f} mt) doğrudan '{direkt_firma.strip()}' firmasına sevk edildi! 'Çeki Listesi' sekmesinden PDF indirebilirsiniz."
                else:
                    st.session_state["basari_mesaji"] = f"✅ Başarıyla stoğa aktarıldı! ({eklenen_sayisi} Top | {toplam_mt:.2f} mt | {toplam_kg:.2f} kg)"
                st.rerun()

# === SEKME 2: STOK YÖNETİMİ ===
with tab2:
    st.subheader("Kalite Bazlı Top Listesi ve Manuel Düzenleme")

    with st.expander("➕ Manuel Yeni Top Ekle"):
        if df_kartela.empty:
            st.warning("Önce 'Özet & Kartela' sekmesinden en az bir kartela kartı oluşturun.")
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
            sc1, sc2 = st.columns(2)
            with sc1:
                mevcut_kaliteler = sorted(depoda["kalite_ad"].unique().tolist())
                sec_svk_kalite = st.selectbox("1. Kalite Adı Seçin", mevcut_kaliteler)
            with sc2:
                kalite_stok = depoda[depoda["kalite_ad"] == sec_svk_kalite].copy()
                kalite_stok["renk_secenek"] = kalite_stok["renk_no"] + (" (" + kalite_stok["renk_adi"] + ")").where(kalite_stok["renk_adi"] != "", "")
                renk_secenekleri = ["Tümü"] + sorted(kalite_stok["renk_secenek"].unique().tolist())
                sec_svk_renk = st.selectbox("2. Renk No Seçin", renk_secenekleri)

            if sec_svk_renk != "Tümü":
                sec_renk_kodu = sec_svk_renk.split(" (")[0].strip()
                filtrelenmis_stok = kalite_stok[kalite_stok["renk_no"] == sec_renk_kodu].copy()
            else:
                filtrelenmis_stok = kalite_stok.copy()

            st.info(f"📦 Seçilen grupta depoda **{len(filtrelenmis_stok)} Top** | **{filtrelenmis_stok['metre'].sum():.2f} mt** | **{filtrelenmis_stok['kg'].sum():.2f} kg** hazır stok bulunuyor.")

            c1, c2 = st.columns(2)
            with c1:
                firma = st.text_input("3. Müşteri / Firma Adı")
            with c2:
                fis_no = st.text_input("Fiş No", value=f"SVK-{datetime.now().strftime('%y%m%d-%H%M')}", key="svk_fis_no")

            filtrelenmis_stok["etiket"] = (
                "ID#" + filtrelenmis_stok["id"].astype(str) +
                " — Renk: " + filtrelenmis_stok["renk_no"] +
                " | " + filtrelenmis_stok["metre"].map("{:.2f}".format) + " mt / " +
                filtrelenmis_stok["kg"].map("{:.2f}".format) + " kg (" + filtrelenmis_stok["boyahane"] + ")"
            )
            secilenler = st.multiselect("4. Sevk Edilecek Topları Seçin", filtrelenmis_stok["etiket"])

            if secilenler:
                secili_df = filtrelenmis_stok[filtrelenmis_stok["etiket"].isin(secilenler)]
                st.write(f"**Seçilen:** {len(secili_df)} Top  |  **{secili_df['metre'].sum():.2f} mt**  |  **{secili_df['kg'].sum():.2f} kg**")

            parca_kesim = st.checkbox("Tek toptan parça kesilecek")
            kesilecek_mt = 0.0
            if parca_kesim and len(secilenler) == 1:
                tek = filtrelenmis_stok[filtrelenmis_stok["etiket"] == secilenler[0]].iloc[0]
                kesilecek_mt = st.number_input("Kesilecek Metre", min_value=0.1, max_value=float(tek["metre"]), step=1.0)

            if st.button("🚚 Sevkiyatı Onayla", type="primary", use_container_width=True):
                if not firma or not secilenler:
                    st.error("Firma adı ve top seçimi zorunludur.")
                else:
                    with st.spinner("Sevkiyat tek seferde işleniyor..."):
                        tarih = datetime.now().strftime("%d.%m.%Y")
                        son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                        svk_rows = []
                        guncellenecek_hucreler = []
                        tum_idler = ws_toplar.col_values(1)

                        for et in secilenler:
                            satir = filtrelenmis_stok[filtrelenmis_stok["etiket"] == et].iloc[0]
                            hedef_id = str(satir["id"]).strip()
                            satir_no = tum_idler.index(hedef_id) + 1

                            if parca_kesim and len(secilenler) == 1 and kesilecek_mt < float(satir["metre"]):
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
                            svk_rows.append([son_svk_id, fis_no, tarih, firma, satir["renk_no"], tr_sayi_yaz(svk_mt), tr_sayi_yaz(svk_kg)])

                        if guncellenecek_hucreler:
                            ws_toplar.update_cells(guncellenecek_hucreler, value_input_option="USER_ENTERED")
                        ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ Sevkiyat ({fis_no}) tamamlandı! 'Çeki Listesi' sekmesinden PDF indirebilirsiniz."
                    st.rerun()

# === SEKME 4: ÇEKİ LİSTESİ ===
with tab4:
    st.subheader("Müşteri Çeki Listesi")
    if df_sevkiyat.empty:
        st.info("Henüz kesilmiş sevkiyat fişi yok.")
    else:
        fisler = df_sevkiyat[["fis_no", "firma", "tarih"]].drop_duplicates().iloc[::-1]
        fisler["secim"] = fisler["fis_no"] + " | " + fisler["firma"] + " (" + fisler["tarih"] + ")"
        secilen_fis = st.selectbox("Çeki Listesi Seçin", fisler["secim"])
        sec_fis_no = secilen_fis.split(" | ")[0]

        manuel_logo = st.file_uploader("Farklı bir logo kullanmak isterseniz yükleyin (Varsayılan: Depodaki logo.png)", type=["png", "jpg", "jpeg"])
        logo_bytes = manuel_logo.getvalue() if manuel_logo else None

        df_sevkiyat["renk_no"] = df_sevkiyat["renk_no"].astype(str)
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
        detay = df_sevkiyat[df_sevkiyat["fis_no"] == sec_fis_no].merge(df_kartela, on="renk_no", how="left")

        ceki_df = pd.DataFrame({
            "Kalite Adı": detay["kalite_ad"].fillna("-"),
            "Renk No": detay["renk_no"],
            "Metre (mt)": detay["metre"].apply(sayi_temizle),
            "Kilo (kg)": detay["kg"].apply(sayi_temizle)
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

        bilgi = fisler[fisler["fis_no"] == sec_fis_no].iloc[0]
        pdf_bytes = pdf_olustur(ceki_df, sec_fis_no, bilgi["firma"], bilgi["tarih"], logo_bytes)
        st.download_button(
            label="📄 PDF İndir (.pdf)",
            data=pdf_bytes,
            file_name=f"Ceki_Listesi_{sec_fis_no}_{bilgi['firma']}.pdf",
            mime="application/pdf",
            type="primary",
            use_container_width=True
        )

# === SEKME 5: RENK EŞLEŞTİRME ===
with tab5:
    st.subheader("Boyahane → Kartela Renk Eşleştirme Havuzu")
    st.dataframe(df_eslestirme, use_container_width=True, hide_index=True)

# === SEKME 6: ÖZET & KARTELA ===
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
