import streamlit as st
import pandas as pd
import hashlib
import urllib.parse
import re

from config_db import (
    ws_katalog_giris,
    KATALOG_GIRIS_KOLONLARI,
    kolonlari_tamamla,
    tum_verileri_yukle,
    onbellegi_temizle,
    drive_gorsel_bytes_getir,
)
from utils import sayi_temizle, tr_kucuk, simdi_damga

_TR_ALFABE = "0123456789abcçdefgğhıijklmnoöprsştuüvyzqwx"
_TR_SIRA_MAP = {ch: idx for idx, ch in enumerate(_TR_ALFABE)}


def _tr_alfabetik_anahtar(metin):
    s = tr_kucuk(str(metin or "").strip())
    return tuple(_TR_SIRA_MAP.get(ch, 100 + ord(ch)) for ch in s)


def _drive_id_ayikla(gorsel_ref):
    s = str(gorsel_ref or "").strip()
    if not s:
        return ""
    m = re.search(r"/d/([a-zA-Z0-9_-]{15,})", s)
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]{15,})", s)
    if m2:
        return m2.group(1)
    if re.fullmatch(r"[a-zA-Z0-9_-]{15,}", s):
        return s
    return ""


def _sifre_ham_temizle(val):
    s = str(val or "").strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _sifre_eslesiyor_mu(girilen_ham, kayitli_ham):
    g = _sifre_ham_temizle(girilen_ham)
    k = _sifre_ham_temizle(kayitli_ham)
    if not g or not k:
        return False

    if tr_kucuk(g) == tr_kucuk(k):
        return True

    if k.lower().startswith("sha256:"):
        hedef_hash = k.split(":", 1)[1].strip().lower()
        aday_metinler = [
            g,
            g.strip(),
            f"haccar_{g}",
            f"haccar:{g}",
            f"{g}_haccar",
            f"haccar_portal_{g}",
        ]
        for aday in aday_metinler:
            if hashlib.sha256(aday.encode("utf-8")).hexdigest().lower() == hedef_hash:
                return True

    return False


def _sifre_kolonu_bul(df):
    adaylar = ["portal_sifre", "portal_şifre", "katalog_sifresi", "katalog_şifresi", "sifre", "şifre"]
    kolon_map = {tr_kucuk(str(c).strip()): c for c in df.columns}
    for aday in adaylar:
        if aday in kolon_map:
            return kolon_map[aday]
    for norm_ad, gercek_ad in kolon_map.items():
        if "sifre" in norm_ad or "şifre" in norm_ad:
            return gercek_ad
    return None


def _katalog_giris_kaydet(firma_adi, telefon):
    try:
        kolonlari_tamamla(ws_katalog_giris, KATALOG_GIRIS_KOLONLARI)
        mevcut = ws_katalog_giris.get_all_values()
        son_id = 0
        if len(mevcut) > 1:
            for r in mevcut[1:]:
                if r and str(r[0]).strip().isdigit():
                    son_id = max(son_id, int(str(r[0]).strip()))
        ws_katalog_giris.append_row(
            [str(son_id + 1), simdi_damga(), firma_adi, telefon, "✅ Onaylı"],
            value_input_option="USER_ENTERED",
        )
        onbellegi_temizle()
    except Exception:
        pass


def musteri_katalog_portali_ciz():
    veriler = tum_verileri_yukle()
    df_kartela = veriler["kartela"]
    df_toplar = veriler["toplar"]

    st.title("🧵 Haccar Tekstil — Online Kumaş & Stok Kataloğu")

    if "portal_musteri" not in st.session_state:
        st.info("Kumaş kartelalarımızı ve anlık depo stoklarımızı görüntülemek için müşteri şifrenizi girin.")
        with st.form("musteri_portal_giris"):
            girilen_sifre = st.text_input("Müşteri Katalog Şifresi", type="password")
            giris_btn = st.form_submit_button("🔓 Kataloğa Giriş Yap", type="primary", use_container_width=True)
            if giris_btn:
                s_temiz = _sifre_ham_temizle(girilen_sifre)
                if not s_temiz:
                    st.error("Lütfen şifrenizi girin.")
                else:
                    onbellegi_temizle()
                    df_musteriler_guncel = tum_verileri_yukle()["musteriler"]

                    if df_musteriler_guncel.empty:
                        st.error("Müşteri tablosu boş görünüyor.")
                    else:
                        sifre_kolonu = _sifre_kolonu_bul(df_musteriler_guncel)
                        if not sifre_kolonu:
                            st.error(f"Tabloda şifre sütunu bulunamadı. Mevcut sütunlar: {list(df_musteriler_guncel.columns)}")
                        else:
                            eslesen_satir = None
                            for _, row in df_musteriler_guncel.iterrows():
                                if _sifre_eslesiyor_mu(s_temiz, row.get(sifre_kolonu, "")):
                                    eslesen_satir = row
                                    break

                            if eslesen_satir is None:
                                st.error("❌ Geçersiz katalog şifresi. Lütfen şifrenizi kontrol edin veya satış temsilcinizle iletişime geçin.")
                            else:
                                p_durum = tr_kucuk(str(eslesen_satir.get("portal_durum", "Aktif")).strip())
                                if p_durum == "pasif":
                                    st.error("⛔ Katalog erişiminiz şu an pasif durumdadır. Lütfen satış temsilcinizle iletişime geçin.")
                                else:
                                    f_ad = str(eslesen_satir.get("firma_adi", "Değerli Müşterimiz")).strip()
                                    f_tel = str(eslesen_satir.get("telefon", "")).strip()
                                    _katalog_giris_kaydet(f_ad, f_tel)
                                    st.session_state["portal_musteri"] = {
                                        "firma_adi": f_ad,
                                        "telefon": f_tel,
                                    }
                                    st.rerun()
        return

    musteri_bilgi = st.session_state["portal_musteri"]
    top_c1, top_c2 = st.columns([4, 1])
    with top_c1:
        st.success(f"👋 Hoş geldiniz, **{musteri_bilgi['firma_adi']}**")
    with top_c2:
        if st.button("🚪 Çıkış Yap", use_container_width=True):
            st.session_state.pop("portal_musteri", None)
            st.rerun()

    if df_kartela.empty:
        st.warning("Henüz katalogda yayınlanmış kumaş bulunmuyor.")
        return

    k_df = df_kartela.copy()
    k_df["renk_no"] = k_df["renk_no"].astype(str).str.strip()
    k_df["kalite_ad"] = k_df["kalite_ad"].fillna("").astype(str).str.strip()
    k_df["renk_adi"] = k_df["renk_adi"].fillna("").astype(str).str.strip()
    if "gorsel_url" not in k_df.columns:
        k_df["gorsel_url"] = ""
    k_df["kalite_norm"] = k_df["kalite_ad"].apply(tr_kucuk)

    if not df_toplar.empty:
        dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
        dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
        dep["metre_num"] = dep["metre"].apply(sayi_temizle)
        stok_grp = dep.groupby("renk_no", as_index=False).agg(
            Top_Sayisi=("id", "count"),
            Toplam_Metre=("metre_num", "sum"),
        )
    else:
        stok_grp = pd.DataFrame(columns=["renk_no", "Top_Sayisi", "Toplam_Metre"])

    k_stok_df = k_df.merge(stok_grp, on="renk_no", how="left")
    k_stok_df["Top_Sayisi"] = k_stok_df["Top_Sayisi"].fillna(0).astype(int)
    k_stok_df["Toplam_Metre"] = k_stok_df["Toplam_Metre"].fillna(0.0)

    f1, f2 = st.columns([2.5, 1])
    with f1:
        arama = st.text_input("🔍 Kumaş veya Renk Ara", placeholder="Örn: Krep Türlü, Tafta, Siyah, 5321...")
    with f2:
        sadece_stokta = st.checkbox("Sadece Stokta Olanlar", value=False)

    if arama.strip():
        q = tr_kucuk(arama.strip())
        maske = (
            k_stok_df["kalite_norm"].apply(lambda x: q in x)
            | k_stok_df["renk_adi"].apply(lambda x: q in tr_kucuk(x))
            | k_stok_df["renk_no"].apply(lambda x: q in tr_kucuk(x))
        )
        k_stok_df = k_stok_df[maske]

    if sadece_stokta:
        k_stok_df = k_stok_df[k_stok_df["Top_Sayisi"] > 0]

    if k_stok_df.empty:
        st.info("Arama kriterlerinize uygun kumaş veya renk bulunamadı.")
        return

    st.markdown("---")
    st.caption("👇 İncelemek istediğiniz **kumaş kalitesinin üzerine dokunun**; kartela fotoğrafı ve tüm renk stokları açılacaktır.")

    kalite_norm_listesi = sorted(
        [kn for kn in k_stok_df["kalite_norm"].unique() if kn],
        key=_tr_alfabetik_anahtar,
    )

    for idx, kn in enumerate(kalite_norm_listesi):
        alt_df = k_stok_df[k_stok_df["kalite_norm"] == kn].copy()
        kalite_ismi = alt_df["kalite_ad"].iloc[0]

        gorsel_ref = ""
        dolu_gorseller = [str(g).strip() for g in alt_df["gorsel_url"].tolist() if str(g).strip()]
        if dolu_gorseller:
            gorsel_ref = dolu_gorseller[0]

        renkler_df = alt_df[~alt_df["renk_no"].str.startswith("KRT-")].copy()
        renkler_df["_renk_sira"] = renkler_df["renk_no"].map(_tr_alfabetik_anahtar)
        renkler_df = renkler_df.sort_values(
            by=["Top_Sayisi", "_renk_sira"], ascending=[False, True]
        )

        toplam_k_top = int(renkler_df["Top_Sayisi"].sum())
        toplam_k_mt = float(renkler_df["Toplam_Metre"].sum())
        renk_adedi = len(renkler_df)

        kartela_rozet = "🖼️ Kartelalı" if gorsel_ref else ""
        baslik = f"🧵 {kalite_ismi} — {renk_adedi} Renk | {toplam_k_top} Top ({toplam_k_mt:,.1f} mt) {kartela_rozet}".strip()

        with st.expander(baslik, expanded=(idx == 0 and bool(arama.strip()))):
            if gorsel_ref:
                img_bytes = drive_gorsel_bytes_getir(gorsel_ref)
                drive_id = _drive_id_ayikla(gorsel_ref)
                yedek_url = f"https://drive.google.com/thumbnail?id={drive_id}&sz=w1600" if drive_id else gorsel_ref

                ic1, ic2 = st.columns([1.3, 1.7])
                with ic1:
                    if img_bytes:
                        st.image(img_bytes, caption=f"{kalite_ismi} — Renk Kartelası", use_container_width=True)
                    elif yedek_url:
                        st.image(yedek_url, caption=f"{kalite_ismi} — Renk Kartelası", use_container_width=True)
                    else:
                        st.warning("Kartela görseli yüklenemedi.")
                with ic2:
                    st.markdown(f"### {kalite_ismi}")
                    st.write(f"**Kayıtlı Renk Çeşidi:** {renk_adedi} Renk")
                    st.write(f"**Hazır Depo Stoğu:** {toplam_k_top} Top / **{toplam_k_mt:,.2f} mt**")
                    st.info("💡 Karteladaki renk numaralarını aşağıdaki stok tablosundan kontrol edip sipariş talebi oluşturabilirsiniz.")
            else:
                st.markdown(f"### {kalite_ismi}")
                st.caption("Bu kalite için henüz kartela fotoğrafı yüklenmemiştir.")

            st.markdown("#### 🎨 Renk & Anlık Depo Stok Listesi")
            if renkler_df.empty:
                st.info("Bu kalite için henüz renk kartı tanımlanmamış.")
            else:
                gosterim_rows = []
                for _, r in renkler_df.iterrows():
                    t_sayi = int(r["Top_Sayisi"])
                    m_val = float(r["Toplam_Metre"])
                    durum_ikon = f"✅ {t_sayi} Top • {m_val:,.1f} mt" if t_sayi > 0 else "⏳ Stokta Yok"
                    gosterim_rows.append({
                        "Renk No": r["renk_no"],
                        "Renk Adı": r["renk_adi"] if r["renk_adi"] else "-",
                        "Stok Durumu": durum_ikon,
                    })

                tablo_yukseklik = min(520, max(160, (len(gosterim_rows) + 1) * 38))
                st.dataframe(
                    pd.DataFrame(gosterim_rows),
                    use_container_width=True,
                    hide_index=True,
                    height=tablo_yukseklik,
                    column_config={
                        "Renk No": st.column_config.TextColumn("Renk No", width="small"),
                        "Renk Adı": st.column_config.TextColumn("Renk Adı", width="medium"),
                        "Stok Durumu": st.column_config.TextColumn("Stok Durumu", width="medium"),
                    },
                )

            wa_metin = (
                f"Merhaba Haccar Tekstil, ben {musteri_bilgi['firma_adi']}.\n"
                f"Online katalogdan *{kalite_ismi}* kumaşı için bilgi / sipariş talebim var."
            )
            wa_link = f"https://wa.me/?text={urllib.parse.quote(wa_metin)}"
            st.link_button(
                f"📲 '{kalite_ismi}' İçin Sipariş / Kartela Talebi Gönder",
                wa_link,
                use_container_width=True,
            )
