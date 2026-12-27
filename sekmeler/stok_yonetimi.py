import streamlit as st
import pandas as pd
from datetime import datetime

from config_db import (
    ws_toplar,
    TOPLAR_KOLONLARI,
    KATALOG_GIRIS_KOLONLARI,
    toplar_baslik_kontrol,
    onbellegi_temizle,
)
from utils import (
    simdi_damga,
    sayi_temizle,
    tr_sayi_yaz,
    tr_kucuk,
    metin_hucre_temizle,
    barkod_temizle,
)
from pdf_service import (
    stok_katalog_gorseli_olustur,
    whatsapp_gorsel_gonder_butonu_ciz,
    musteri_katalog_link_paylas_ciz,
)


def render_stok_yonetimi(df_kartela, df_toplar, df_katalog_giris, aktif_kullanici, admin_mi):
    st.subheader("📦 Kalite Bazlı Top Listesi, Raf & Palet Yönetimi")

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
            kartela_secenekleri = (df_kartela["renk_no"].astype(str) + " | " + df_kartela["kalite_ad"] + " (" + df_kartela["renk_adi"] + ")").tolist()
            m_kartela = st.selectbox(
                "Kalite & Renk Seç *",
                options=kartela_secenekleri,
                index=None,
                placeholder="Lütfen önce kumaş kalitesi ve rengi seçin...",
                key="manuel_k"
            )
            mc_b1, mc_b2 = st.columns(2)
            with mc_b1: m_boyahane = st.text_input("Boyahane / Kaynak", value="Manuel Giriş", key="manuel_b")
            with mc_b2: m_barkod = st.text_input("Barkod No (Varsa)", placeholder="Okutun veya yazın...", key="manuel_barkod")
            mc_mt, mc_kg = st.columns(2)
            with mc_mt: m_mt = st.number_input("Metre (mt)", min_value=0.0, step=0.5, format="%.2f", key="manuel_mt")
            with mc_kg: m_kg = st.number_input("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f", key="manuel_kg")
            mc_raf, mc_not = st.columns([1, 2])
            with mc_raf: m_raf = st.text_input("🗄️ Raf Numarası", placeholder="Örn: A-12, Raf 3...", key="manuel_raf")
            with mc_not: m_konum_notu = st.text_input("🪵 Palet / Konum Notu (Rafta değilse)", placeholder="Örn: Palet 2 üzeri, Giriş sağ palet...", key="manuel_konum_notu")

            temiz_m_barkod_on = barkod_temizle(m_barkod)
            mevcut_barkodlar_on = set(df_toplar["barkod"].apply(barkod_temizle).tolist()) if (not df_toplar.empty and "barkod" in df_toplar.columns) else set()
            manuel_mukerrer_var = bool(temiz_m_barkod_on and temiz_m_barkod_on in mevcut_barkodlar_on)
            manuel_mukerrer_onay = True
            if manuel_mukerrer_var:
                st.warning(f"⚠️ **{temiz_m_barkod_on}** barkodlu top sistemde zaten kayıtlı görünüyor.")
                manuel_mukerrer_onay = st.checkbox("⚠️ Bu barkodu yine de yeni top olarak eklemek istediğime eminim", value=False, key="manuel_mukerrer_onay_chk")

            if st.button("✅ Topu Stoğa Ekle", type="primary", use_container_width=True, key="btn_manuel_top_ekle"):
                if not m_kartela:
                    st.error("⚠️ Lütfen önce 'Kalite & Renk Seç' kutusundan kumaş ve renk seçin!")
                elif m_mt <= 0:
                    st.error("Metre 0'dan büyük olmalı.")
                elif manuel_mukerrer_var and not manuel_mukerrer_onay:
                    st.warning("⚠️ Devam etmek için yukarıdaki 'eminim' onay kutucuğunu işaretleyin.")
                else:
                    toplar_baslik_kontrol()
                    sec_r = m_kartela.split(" | ")[0].strip()
                    yeni_id = int(pd.to_numeric(df_toplar["id"]).max()) + 1 if not df_toplar.empty else 1
                    ws_toplar.append_row([
                        yeni_id, sec_r, m_boyahane.strip(), "-",
                        tr_sayi_yaz(m_mt), tr_sayi_yaz(m_kg), "Depoda",
                        temiz_m_barkod_on, aktif_kullanici, simdi_damga(),
                        m_raf.strip(), m_konum_notu.strip()
                    ], value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ **{m_kartela}** ({m_mt:.2f} mt) **{aktif_kullanici}** tarafından stoğa eklendi!"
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
        gorunen_df = df_tam[maske].reset_index(drop=True)

        m1, m2, m3 = st.columns(3)
        m1.metric("Listelenen Top", f"{len(gorunen_df)} Top")
        m2.metric("Toplam Metre", f"{float(gorunen_df['metre'].sum()):.2f} mt")
        m3.metric("Toplam Kilo", f"{float(gorunen_df['kg'].sum()):.2f} kg")

        duzenlenecek_kolonlar = [
            "kalite_ad", "renk_adi", "renk_no", "metre",
            "boyahane", "boyahane_kodu", "raf_no", "konum_notu",
            "kg", "barkod", "durum", "id", "ekleyen", "ekleme_tarihi"
        ]
        duzenlenen = st.data_editor(
            gorunen_df[duzenlenecek_kolonlar], num_rows="dynamic" if admin_mi else "fixed", use_container_width=True, hide_index=True,
            disabled=["id", "kalite_ad", "renk_adi", "ekleyen", "ekleme_tarihi"],
            column_config={
                "kalite_ad": st.column_config.TextColumn("Kalite Adı"),
                "renk_adi": st.column_config.TextColumn("Renk Adı"),
                "renk_no": st.column_config.SelectboxColumn("Renk No", options=df_k_map["renk_no"].tolist() if not df_k_map.empty else None),
                "metre": st.column_config.NumberColumn("Metre (mt)", min_value=0.0, step=0.1, format="%.2f"),
                "boyahane": st.column_config.TextColumn("Boyahane"),
                "boyahane_kodu": st.column_config.TextColumn("Boyahane Kodu"),
                "raf_no": st.column_config.TextColumn("🗄️ Raf No"),
                "konum_notu": st.column_config.TextColumn("🪵 Palet / Konum Notu"),
                "kg": st.column_config.NumberColumn("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f"),
                "barkod": st.column_config.TextColumn("Barkod No"),
                "durum": st.column_config.SelectboxColumn("Durum", options=["Depoda", "Sevk Edildi"], default="Depoda"),
                "id": st.column_config.NumberColumn("Top ID", format="%d"),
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
                        guncel_parca.at[idx, "ekleyen"] = aktif_kullanici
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
