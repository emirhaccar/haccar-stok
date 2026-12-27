import streamlit as st
import pandas as pd

from config_db import (
    tum_verileri_yukle,
    drive_gorsel_bytes_getir,
    musteri_portal_sifre_kaydet,
    katalog_giris_log_yaz,
)
from utils import (
    sayi_temizle,
    tr_kucuk,
    tr_gsm_gecerli_mi,
    akilli_cari_dogrula,
)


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

    if not st.session_state.get("portal_giris_tamam"):
        c_sol, c_orta, c_sag = st.columns([0.5, 2, 0.5])
        with c_orta:
            with st.container(border=True):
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
