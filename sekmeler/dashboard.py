import streamlit as st
import pandas as pd
from datetime import datetime, timedelta

from utils import sayi_temizle, tr_kucuk


def _iade_fisi_mi(fis_no):
    s = tr_kucuk(str(fis_no or "").strip())
    return s.startswith("iade-") or s.startswith("iade_")


def render_admin_dashboard(df_kartela, df_toplar, df_sevkiyat, df_musteriler):
    st.subheader("📈 Yönetim Özeti & Operasyon Raporu")
    st.caption(f"Son güncelleme: {datetime.now().strftime('%d.%m.%Y %H:%M')}  |  Yalnızca Admin görünümü")

    # --- 1. VERİ HAZIRLIĞI ---
    bugun = datetime.now().date()
    hafta_basi = bugun - timedelta(days=bugun.weekday())  # Pazartesi
    ay_basi = bugun.replace(day=1)

    k_map = df_kartela.copy() if not df_kartela.empty else pd.DataFrame(columns=["renk_no", "kalite_ad", "renk_adi"])
    k_map["renk_no"] = k_map["renk_no"].astype(str).str.strip()

    # Depo verisi
    if not df_toplar.empty:
        dep_df = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
        dep_df["renk_no"] = dep_df["renk_no"].astype(str).str.strip()
        dep_df["mt_num"] = dep_df["metre"].apply(sayi_temizle)
        dep_df["kg_num"] = dep_df["kg"].apply(sayi_temizle)
        dep_df = dep_df.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        dep_df["kalite_ad"] = dep_df["kalite_ad"].fillna("Diğer / Tanımsız")
        dep_df["renk_adi"] = dep_df["renk_adi"].fillna("")
    else:
        dep_df = pd.DataFrame(columns=["id", "renk_no", "mt_num", "kg_num", "kalite_ad", "renk_adi"])

    toplam_depo_mt = float(dep_df["mt_num"].sum()) if not dep_df.empty else 0.0
    toplam_depo_kg = float(dep_df["kg_num"].sum()) if not dep_df.empty else 0.0
    toplam_depo_top = int(len(dep_df))

    # Sevkiyat + İade verisi (İadeler eksi metraj olarak netleştirilir)
    if not df_sevkiyat.empty:
        svk_df = df_sevkiyat.copy()
        svk_df["fis_no_str"] = svk_df["fis_no"].fillna("").astype(str).str.strip()
        svk_df["renk_no"] = svk_df["renk_no"].astype(str).str.strip()
        svk_df["mt_num"] = svk_df["metre"].apply(sayi_temizle)
        svk_df["kg_num"] = svk_df["kg"].apply(sayi_temizle)
        svk_df["iade_mi"] = svk_df["fis_no_str"].apply(_iade_fisi_mi) | (svk_df["mt_num"] < 0)
        svk_df["net_top_isaret"] = svk_df["iade_mi"].apply(lambda x: -1 if x else 1)
        svk_df["tarih_dt"] = pd.to_datetime(svk_df["tarih"], format="%d.%m.%Y", errors="coerce")
        svk_df["tarih_date"] = svk_df["tarih_dt"].dt.date
        svk_df = svk_df.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
        svk_df["kalite_ad"] = svk_df["kalite_ad"].fillna("Diğer / Tanımsız")
    else:
        svk_df = pd.DataFrame(columns=["fis_no", "fis_no_str", "firma", "renk_no", "mt_num", "kg_num", "iade_mi", "net_top_isaret", "tarih_dt", "tarih_date", "kalite_ad"])

    valid_svk = svk_df[svk_df["tarih_date"].notna()].copy() if not svk_df.empty else pd.DataFrame()

    haftalik_svk = valid_svk[valid_svk["tarih_date"] >= hafta_basi] if not valid_svk.empty else pd.DataFrame()
    aylik_svk = valid_svk[valid_svk["tarih_date"] >= ay_basi] if not valid_svk.empty else pd.DataFrame()

    haftalik_mt = float(haftalik_svk["mt_num"].sum()) if not haftalik_svk.empty else 0.0
    haftalik_top = int(haftalik_svk["net_top_isaret"].sum()) if not haftalik_svk.empty else 0

    aylik_mt = float(aylik_svk["mt_num"].sum()) if not aylik_svk.empty else 0.0
    aylik_top = int(aylik_svk["net_top_isaret"].sum()) if not aylik_svk.empty else 0
    aylik_normal = aylik_svk[~aylik_svk["iade_mi"]] if not aylik_svk.empty else pd.DataFrame()
    aylik_fis = int(aylik_normal["fis_no_str"].nunique()) if not aylik_normal.empty else 0
    aylik_iade_mt = float(aylik_svk[aylik_svk["iade_mi"]]["mt_num"].abs().sum()) if not aylik_svk.empty else 0.0

    # --- 2. ÜST KPI METRİK KARTLARI (3 KART) ---
    m1, m2, m3 = st.columns(3)
    m1.metric("📦 Anlık Hazır Stok", f"{toplam_depo_mt:,.2f} mt", f"{toplam_depo_top} Top  |  {toplam_depo_kg:,.1f} kg")
    m2.metric("📅 Bu Hafta Net Sevk", f"{haftalik_mt:,.2f} mt", f"{haftalik_top} Net Top (Pzt'den beri)")
    aylik_alt_not = f"{aylik_top} Top  |  {aylik_fis} Çeki" + (f" (↩️ -{aylik_iade_mt:,.1f} mt)" if aylik_iade_mt > 0 else "")
    m3.metric("🗓️ Bu Ay Net Sevk", f"{aylik_mt:,.2f} mt", aylik_alt_not)

    st.markdown("---")

    # --- 3. KUMAŞ KALİTESİ BAZLI STOK & BU AY NET SEVKİYAT ÖZETİ ---
    st.markdown("#### 🧵 Kumaş Kalitesi Bazlı Stok & Bu Ay Net Sevkiyat Durumu")
    if dep_df.empty and aylik_svk.empty:
        st.info("Henüz stok veya sevkiyat verisi bulunmuyor.")
    else:
        depo_kalite = (
            dep_df.groupby("kalite_ad", as_index=False)
            .agg(Depo_Top=("id", "count"), Depo_Mt=("mt_num", "sum"), Depo_Kg=("kg_num", "sum"))
            if not dep_df.empty else pd.DataFrame(columns=["kalite_ad", "Depo_Top", "Depo_Mt", "Depo_Kg"])
        )
        ay_kalite = (
            aylik_svk.groupby("kalite_ad", as_index=False)
            .agg(Bu_Ay_Top=("net_top_isaret", "sum"), Bu_Ay_Sevk_Mt=("mt_num", "sum"))
            if not aylik_svk.empty else pd.DataFrame(columns=["kalite_ad", "Bu_Ay_Top", "Bu_Ay_Sevk_Mt"])
        )
        kalite_ozet = pd.merge(depo_kalite, ay_kalite, on="kalite_ad", how="outer").fillna(0)
        kalite_ozet = kalite_ozet.sort_values("Depo_Mt", ascending=False).reset_index(drop=True)

        st.dataframe(
            kalite_ozet.rename(columns={
                "kalite_ad": "Kumaş Kalitesi",
                "Depo_Top": "Depo (Top)",
                "Depo_Mt": "Depo (mt)",
                "Depo_Kg": "Depo (kg)",
                "Bu_Ay_Top": "Bu Ay Net (Top)",
                "Bu_Ay_Sevk_Mt": "Bu Ay Net (mt)",
            }),
            use_container_width=True,
            hide_index=True,
            column_config={
                "Depo (Top)": st.column_config.NumberColumn(format="%d"),
                "Depo (mt)": st.column_config.NumberColumn(format="%.2f"),
                "Depo (kg)": st.column_config.NumberColumn(format="%.2f"),
                "Bu Ay Net (Top)": st.column_config.NumberColumn(format="%d"),
                "Bu Ay Net (mt)": st.column_config.NumberColumn(format="%.2f"),
            }
        )

    st.markdown("---")

    # --- 4. DÖNEMSEL NET SEVKİYAT RAPORU (AYLIK / HAFTALIK) & MÜŞTERİ DAĞILIMI ---
    col_rapor, col_musteri = st.columns([1.2, 1])

    with col_rapor:
        st.markdown("#### 📊 Dönemsel Net Sevkiyat Raporu")
        periyot = st.radio("Rapor Periyodu", ["Aylık Bazda", "Haftalık Bazda"], horizontal=True, key="admin_rapor_periyot")

        if valid_svk.empty:
            st.info("Henüz tarihli sevkiyat kaydı bulunmuyor.")
        else:
            rapor_kaynak = valid_svk.copy()
            rapor_kaynak["normal_fis_no"] = rapor_kaynak["fis_no_str"].where(~rapor_kaynak["iade_mi"], pd.NA)
            if periyot == "Aylık Bazda":
                rapor_kaynak["Donem_Sira"] = rapor_kaynak["tarih_dt"].dt.to_period("M")
                rapor_kaynak["Dönem"] = rapor_kaynak["tarih_dt"].dt.strftime("%Y-%m")
                grup_df = (
                    rapor_kaynak.groupby(["Donem_Sira", "Dönem"], as_index=False)
                    .agg(
                        Fis_Sayisi=("normal_fis_no", "nunique"),
                        Top=("net_top_isaret", "sum"),
                        Sevk_Mt=("mt_num", "sum"),
                        Sevk_Kg=("kg_num", "sum"),
                    )
                    .sort_values("Donem_Sira", ascending=False)
                    .head(12)
                )
            else:
                rapor_kaynak["Hafta_Basi"] = rapor_kaynak["tarih_dt"] - pd.to_timedelta(rapor_kaynak["tarih_dt"].dt.weekday, unit="D")
                rapor_kaynak["Dönem"] = rapor_kaynak["Hafta_Basi"].dt.strftime("%d.%m.%Y") + " Haftası"
                grup_df = (
                    rapor_kaynak.groupby(["Hafta_Basi", "Dönem"], as_index=False)
                    .agg(
                        Fis_Sayisi=("normal_fis_no", "nunique"),
                        Top=("net_top_isaret", "sum"),
                        Sevk_Mt=("mt_num", "sum"),
                        Sevk_Kg=("kg_num", "sum"),
                    )
                    .sort_values("Hafta_Basi", ascending=False)
                    .head(12)
                )

            chart_df = grup_df.iloc[::-1].set_index("Dönem")[["Sevk_Mt"]]
            st.bar_chart(chart_df, height=220)

            st.dataframe(
                grup_df[["Dönem", "Fis_Sayisi", "Top", "Sevk_Mt", "Sevk_Kg"]].rename(columns={
                    "Fis_Sayisi": "Fiş",
                    "Sevk_Mt": "Net (mt)",
                    "Sevk_Kg": "Net (kg)",
                }),
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Fiş": st.column_config.NumberColumn(format="%d"),
                    "Top": st.column_config.NumberColumn(format="%d"),
                    "Net (mt)": st.column_config.NumberColumn(format="%.2f"),
                    "Net (kg)": st.column_config.NumberColumn(format="%.2f"),
                }
            )

    with col_musteri:
        st.markdown("#### 🏆 En Çok Net Satış Yapılan Müşteriler")
        musteri_filtre = st.radio("Zaman Aralığı", ["Bu Ay", "Tüm Zamanlar"], horizontal=True, key="admin_musteri_periyot")
        m_kaynak = aylik_svk.copy() if musteri_filtre == "Bu Ay" else valid_svk.copy()

        if m_kaynak.empty:
            st.info("Seçili aralıkta müşteri sevkiyatı bulunmuyor.")
        else:
            m_kaynak["normal_fis_no"] = m_kaynak["fis_no_str"].where(~m_kaynak["iade_mi"], pd.NA)
            mus_ozet = (
                m_kaynak.groupby("firma", as_index=False)
                .agg(
                    Fis=("normal_fis_no", "nunique"),
                    Top=("net_top_isaret", "sum"),
                    Toplam_Mt=("mt_num", "sum"),
                )
                .sort_values("Toplam_Mt", ascending=False)
                .head(15)
                .reset_index(drop=True)
            )
            st.dataframe(
                mus_ozet.rename(columns={
                    "firma": "Müşteri / Firma",
                    "Fis": "Fiş",
                    "Toplam_Mt": "Net Sevk (mt)",
                }),
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Fiş": st.column_config.NumberColumn(format="%d"),
                    "Top": st.column_config.NumberColumn(format="%d"),
                    "Net Sevk (mt)": st.column_config.NumberColumn(format="%.2f"),
                }
            )
