import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import base64
import os
import time

st.set_page_config(
    page_title="Haccar Tekstil | Stok & Sevkiyat Programı",
    layout="wide",
    initial_sidebar_state="auto"
)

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

from config_db import tum_verileri_yukle, kullanicilari_getir_cached
from utils import sayi_temizle, musteri_tam_adres_bul
from pdf_service import (
    pdf_zarf_olustur,
    zarf_yazdir_butonu_ciz,
    whatsapp_pdf_gonder_butonu_ciz,
    sabit_logo_yol_getir,
)
from portal_musteri import musteri_katalog_portali_ciz
from sekmeler.dashboard import render_admin_dashboard
from sekmeler.fis_yukle import render_fis_yukle
from sekmeler.stok_yonetimi import render_stok_yonetimi
from sekmeler.sevkiyat import render_sevkiyat
from sekmeler.ceki_listesi import render_ceki_listesi
from sekmeler.yonetim import render_renk_eslestirme, render_ozet_kartela_musteriler

# Müşteri Canlı Stok Kataloğu Portalı (?musteri=1)
if str(st.query_params.get("musteri", "")).strip().lower() in ("1", "true", "evet", "katalog"):
    musteri_katalog_portali_ciz()
    st.stop()


def giris_logosu_html_getir():
    adaylar = ["logo_hd.png", "logo_hd.jpg", "logo_hd.jpeg", "LOGO_HD.png", "LOGO_HD.jpg"]
    secilen_yol = next((p for p in adaylar if os.path.exists(p)), None) or sabit_logo_yol_getir()
    if not secilen_yol or not os.path.exists(secilen_yol):
        return None
    ext = os.path.splitext(secilen_yol)[1].lower()
    mime = "image/png" if ext == ".png" else "image/jpeg"
    with open(secilen_yol, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"""
        <div style="text-align:center; margin-bottom: 10px;">
            <img src="data:{mime};base64,{b64}"
                 style="width: 210px; max-width: 72%; height: auto; border-radius: 6px; object-fit: contain;" />
        </div>
    """


def sifre_kontrol():
    if st.session_state.get("giris_yapildi") is True:
        return

    df_kul = kullanicilari_getir_cached()
    aktif_kul = df_kul[df_kul["durum"].astype(str).str.strip().str.lower() != "pasif"].copy()
    if aktif_kul.empty:
        varsayilan_sifre = str(st.secrets.get("APP_PASSWORD", "1234")).strip()
        aktif_kul = pd.DataFrame([{"kullanici_adi": "Emir", "sifre": varsayilan_sifre, "rol": "Admin", "durum": "Aktif"}])

    kullanici_listesi = aktif_kul["kullanici_adi"].astype(str).str.strip().tolist()
    _, c_orta, _ = st.columns([1, 1.3, 1])
    with c_orta:
        logo_html = giris_logosu_html_getir()
        if logo_html:
            st.markdown(logo_html, unsafe_allow_html=True)
        else:
            st.markdown("<h2 style='text-align:center;'>🧵 HACCAR TEKSTİL</h2>", unsafe_allow_html=True)
        st.markdown("<h3 style='text-align:center; margin-top:0;'>Stok & Sevkiyat Programı</h3>", unsafe_allow_html=True)
        st.markdown("---")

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
                st.session_state.pop("aktif_sekme", None)
                st.rerun()
            else:
                st.error("Hatalı şifre!")
    st.stop()


sifre_kontrol()

AKTIF_KULLANICI = st.session_state.get("aktif_kullanici", "Emir")
AKTIF_ROL = st.session_state.get("aktif_rol", "Admin")
ADMIN_MI = (AKTIF_ROL.strip().lower() == "admin")

veriler = tum_verileri_yukle()
df_kartela = veriler["kartela"].copy()
df_eslestirme = veriler["eslestirme"].copy()
df_toplar = veriler["toplar"].copy()
df_sevkiyat = veriler["sevkiyat"].copy()
df_musteriler = veriler["musteriler"].copy()
df_kullanicilar = veriler["kullanicilar"].copy()
df_katalog_giris = veriler["katalog_giris"].copy()

OPERASYON_SEKMELERI = [
    "📸 Boyahane Fişi Yükle",
    "📦 Stok Yönetimi",
    "🚚 Sevkiyat Yap",
    "📄 Çeki Listesi",
    "🎨 Kartela & Renk Tanımlama",
    "📊 Özet, Kartela & Müşteriler"
]

SEKMELER = (["📈 Yönetim Özeti"] + OPERASYON_SEKMELERI) if ADMIN_MI else OPERASYON_SEKMELERI

if "aktif_sekme" not in st.session_state or st.session_state["aktif_sekme"] not in SEKMELER:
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
        dep_sayac = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"]
        dep_mt_ozet = float(dep_sayac["metre"].apply(sayi_temizle).sum()) if not dep_sayac.empty else 0.0
        st.caption(f"📦 **Depoda:** {len(dep_sayac)} Top  |  {dep_mt_ozet:,.2f} mt")

        hatali_sayac = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Hatalı"]
        if not hatali_sayac.empty:
            hatali_mt_ozet = float(hatali_sayac["metre"].apply(sayi_temizle).sum())
            st.caption(f"⚠️ **Hatalı Havuz:** {len(hatali_sayac)} Top  |  {hatali_mt_ozet:,.2f} mt")
    if not df_katalog_giris.empty:
        onayli_sayisi = sum(1 for x in df_katalog_giris["kayitli_cari_durumu"].astype(str) if x.startswith("✅"))
        st.caption(f"👁️ **Katalog Girişi:** {onayli_sayisi} onaylı / {len(df_katalog_giris)} toplam")
    st.markdown("")
    if st.button("🚪 Çıkış Yap", use_container_width=True, key="btn_cikis_yap"):
        st.session_state["giris_yapildi"] = False
        st.session_state.pop("aktif_kullanici", None)
        st.session_state.pop("aktif_rol", None)
        st.session_state.pop("aktif_sekme", None)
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

            zc_in1, zc_in2 = st.columns([1.2, 1])
            with zc_in1:
                anlik_ambar = st.text_input("🚚 Ambar / Nakliyeci Adı (Zarf için zorunlu) *", value=wa_bilgi.get("ambar", ""), placeholder="Örn: Bursa Anadolu Ambarı, Aras Kargo...", key="anlik_zarf_ambar")
            with zc_in2:
                anlik_aciklama = st.text_input("📝 Zarf Açıklaması (İsteğe bağlı)", placeholder="Örn: Şube teslim, İrsaliye içindedir...", key="anlik_zarf_aciklama")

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
                    try:
                        zarf_pdf_anlik = pdf_zarf_olustur(
                            anlik_ambar.strip(),
                            wa_bilgi["firma"],
                            anlik_adres_db,
                            anlik_tel_son,
                            wa_bilgi["top_sayisi"],
                            telefon_ekle=anlik_tel_ekle,
                            aciklama_metni=anlik_aciklama.strip(),
                        )
                    except TypeError:
                        zarf_pdf_anlik = pdf_zarf_olustur(
                            anlik_ambar.strip(),
                            wa_bilgi["firma"],
                            anlik_adres_db,
                            anlik_tel_son,
                            wa_bilgi["top_sayisi"],
                            telefon_ekle=anlik_tel_ekle,
                        )
                    zarf_dosya_anlik = f"Zarf_{wa_bilgi['fis_no']}.pdf"
                    zarf_yazdir_butonu_ciz(zarf_pdf_anlik, zarf_dosya_anlik, "✉️ Zarf Yazdır", "yeni_svk_zarf")
                else:
                    st.button("✉️ Zarf Yazdır (Ambar Adı Girin)", disabled=True, use_container_width=True, key="btn_anlik_zarf_pasif")
    else:
        del st.session_state["son_sevkiyat_wa"]

# --- SEKME YÖNLENDİRİCİ ---
if ADMIN_MI and aktif_sekme == "📈 Yönetim Özeti":
    render_admin_dashboard(df_kartela, df_toplar, df_sevkiyat, df_musteriler)
elif aktif_sekme == "📸 Boyahane Fişi Yükle":
    render_fis_yukle(df_kartela, df_eslestirme, df_toplar, df_sevkiyat, df_musteriler, AKTIF_KULLANICI, aktif_sekme)
elif aktif_sekme == "📦 Stok Yönetimi":
    render_stok_yonetimi(df_kartela, df_toplar, df_musteriler, df_katalog_giris, AKTIF_KULLANICI, ADMIN_MI, df_sevkiyat=df_sevkiyat)
elif aktif_sekme == "🚚 Sevkiyat Yap":
    render_sevkiyat(df_kartela, df_toplar, df_sevkiyat, df_musteriler, AKTIF_KULLANICI, aktif_sekme)
elif aktif_sekme == "📄 Çeki Listesi":
    render_ceki_listesi(df_kartela, df_toplar, df_sevkiyat, df_musteriler, AKTIF_KULLANICI)
elif aktif_sekme == "🎨 Kartela & Renk Tanımlama":
    render_renk_eslestirme(df_eslestirme, df_kartela)
elif aktif_sekme == "📊 Özet, Kartela & Müşteriler":
    render_ozet_kartela_musteriler(df_kartela, df_toplar, df_musteriler, df_kullanicilar, df_katalog_giris, ADMIN_MI)
