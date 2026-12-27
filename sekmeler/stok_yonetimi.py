import streamlit as st
import pandas as pd
from datetime import datetime
import hashlib
import re

from config_db import (
    ws_toplar,
    ws_musteriler,
    TOPLAR_KOLONLARI,
    MUSTERI_KOLONLARI,
    KATALOG_GIRIS_KOLONLARI,
    kolonlari_tamamla,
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


def _tel_sadece_rakam(tel_raw):
    return re.sub(r"\D", "", str(tel_raw or ""))


def admin_sifre_hashle(sifre_ham):
    temiz = metin_hucre_temizle(sifre_ham)
    return "sha256:" + hashlib.sha256(("HCR_SALT_2026_" + temiz).encode("utf-8")).hexdigest()


def musteri_portal_yetki_guncelle(firma_adi, telefon, yeni_durum, yeni_sifre_ham=None):
    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
    tum_m = ws_musteriler.get_all_values()
    if len(tum_m) <= 1:
        return False

    baslik = tum_m[0]
    f_idx = baslik.index("firma_adi")
    t_idx = baslik.index("telefon")
    s_idx = baslik.index("portal_sifre")
    d_idx = baslik.index("portal_durum")

    hedef_f = tr_kucuk(metin_hucre_temizle(firma_adi))
    hedef_t = _tel_sadece_rakam(telefon)

    for r_i, row in enumerate(tum_m[1:], start=2):
        r_f = tr_kucuk(metin_hucre_temizle(row[f_idx])) if len(row) > f_idx else ""
        r_t = _tel_sadece_rakam(row[t_idx]) if len(row) > t_idx else ""
        if r_f == hedef_f and (not hedef_t or r_t == hedef_t):
            ws_musteriler.update_cell(r_i, d_idx + 1, metin_hucre_temizle(yeni_durum))
            if yeni_sifre_ham is not None:
                deger = admin_sifre_hashle(yeni_sifre_ham) if metin_hucre_temizle(yeni_sifre_ham) else ""
                ws_musteriler.update_cell(r_i, s_idx + 1, deger)
            return True
    return False


def render_stok_yonetimi(df_kartela, df_toplar, df_musteriler, df_katalog_giris, aktif_kullanici, admin_mi):
    st.subheader("📦 Kalite Bazlı Top Listesi, Raf & Palet Yönetimi")

    onay_bekleyen_var = False
    if admin_mi and not df_musteriler.empty and "portal_durum" in df_musteriler.columns:
        onay_bekleyen_var = any(
            str(x).strip() == "Onay Bekliyor"
            for x in df_musteriler["portal_durum"].fillna("")
        )

    with st.expander("🔐 Müşteri Canlı Stok Kataloğu Onay & Erişim Yönetimi", expanded=onay_bekleyen_var):
        st.markdown("**1. Müşteriye Gönderilecek Katalog Linki**")
        st.caption("Müşteriler bu linkten şifre ile başvuru yapar; yalnızca Admin onayladığı firmalar stokları görebilir.")
        musteri_katalog_link_paylas_ciz()

        if admin_mi and not df_musteriler.empty:
            st.markdown("---")
            st.markdown("**2. Müşteri Erişim Onayları & Yetki Kontrolü**")
            mus_df = df_musteriler.copy()
            if "portal_durum" not in mus_df.columns:
                mus_df["portal_durum"] = ""
            if "portal_sifre" not in mus_df.columns:
                mus_df["portal_sifre"] = ""

            mus_df["firma_temiz"] = mus_df["firma_adi"].fillna("").astype(str).str.strip()
            mus_df["tel_temiz"] = mus_df["telefon"].fillna("").astype(str).str.strip()
            mus_df["durum_temiz"] = mus_df["portal_durum"].fillna("").astype(str).str.strip()
            mus_df = mus_df[mus_df["firma_temiz"] != ""].reset_index(drop=True)

            bekleyenler = mus_df[mus_df["durum_temiz"] == "Onay Bekliyor"].reset_index(drop=True)
            onaylilar = mus_df[mus_df["durum_temiz"] == "Onaylı"].reset_index(drop=True)

            if not bekleyenler.empty:
                st.warning(f"⏳ **Onay Bekleyen {len(bekleyenler)} Müşteri Talebi Var!**")
                for b_i, b_row in bekleyenler.iterrows():
                    bc1, bc2, bc3 = st.columns([2.5, 1, 1])
                    with bc1:
                        st.write(f"🏢 **{b_row['firma_temiz']}**  |  📞 {b_row['tel_temiz']}")
                    with bc2:
                        if st.button("✅ Onayla", type="primary", use_container_width=True, key=f"btn_mus_onayla_{b_i}"):
                            musteri_portal_yetki_guncelle(b_row["firma_temiz"], b_row["tel_temiz"], "Onaylı")
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"✅ **{b_row['firma_temiz']}** katalog erişimi onaylandı!"
                            st.rerun()
                    with bc3:
                        if st.button("❌ Reddet", use_container_width=True, key=f"btn_mus_reddet_{b_i}"):
                            musteri_portal_yetki_guncelle(b_row["firma_temiz"], b_row["tel_temiz"], "Engelli", "")
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"❌ **{b_row['firma_temiz']}** talebi reddedildi."
                            st.rerun()
                st.markdown("")

            secenek_listesi = [
                f"{r['firma_temiz']} ({r['tel_temiz']}) — [{r['durum_temiz'] if r['durum_temiz'] else 'Yetkisiz'}]"
                for _, r in mus_df.iterrows()
            ]
            sec_m_idx = st.selectbox(
                "Müşteri Seçerek Erişim Durumunu / Şifresini Yönetin",
                options=range(len(secenek_listesi)),
                format_func=lambda i: secenek_listesi[i],
                key="admin_portal_mus_sec"
            )
            sec_m = mus_df.iloc[sec_m_idx]
            mc_s1, mc_s2, mc_s3 = st.columns([1.6, 1, 1])
            with mc_s1:
                manuel_yeni_sifre = st.text_input(
                    "Yeni Şifre Tanımla / Sıfırla (Opsiyonel)",
                    placeholder="Boş bırakırsanız mevcut şifre korunur...",
                    key="admin_portal_yeni_sifre"
                )
            with mc_s2:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("✅ Onaylı Yap / Kaydet", type="primary", use_container_width=True, key="btn_admin_mus_onayli_yap"):
                    yeni_s = manuel_yeni_sifre.strip() if manuel_yeni_sifre.strip() else None
                    musteri_portal_yetki_guncelle(sec_m["firma_temiz"], sec_m["tel_temiz"], "Onaylı", yeni_s)
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ **{sec_m['firma_temiz']}** onaylı müşteri olarak güncellendi!"
                    st.rerun()
            with mc_s3:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("⛔ Erişimi Kapat", use_container_width=True, key="btn_admin_mus_kapat"):
                    musteri_portal_yetki_guncelle(sec_m["firma_temiz"], sec_m["tel_temiz"], "Engelli", "")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"⛔ **{sec_m['firma_temiz']}** katalog erişimi kapatıldı!"
                    st.rerun()

            if not onaylilar.empty:
                with st.expander(f"🟢 Onaylı Katalog Müşterileri ({len(onaylilar)} Firma)", expanded=False):
                    st.dataframe(
                        onaylilar[["firma_temiz", "tel_temiz"]].rename(columns={
                            "firma_temiz": "Firma Adı",
                            "tel_temiz": "Telefon"
                        }),
                        use_container_width=True,
                        hide_index=True
                    )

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

    # Depodaki topları ortak hazırlama
    depoda_hazir_df = pd.DataFrame()
    if not df_toplar.empty:
        tmp_dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
        if not tmp_dep.empty:
            tmp_dep["id_int"] = pd.to_numeric(tmp_dep["id"], errors="coerce").fillna(0).astype(int)
            tmp_dep["renk_no"] = tmp_dep["renk_no"].astype(str).str.strip()
            tmp_dep["metre_num"] = tmp_dep["metre"].apply(sayi_temizle)
            tmp_dep["kg_num"] = tmp_dep["kg"].apply(sayi_temizle)
            tmp_dep["barkod_temiz"] = tmp_dep["barkod"].apply(barkod_temizle) if "barkod" in tmp_dep.columns else ""
            k_ref = df_kartela.copy() if not df_kartela.empty else pd.DataFrame(columns=["renk_no", "kalite_ad", "renk_adi"])
            k_ref["renk_no"] = k_ref["renk_no"].astype(str).str.strip()
            tmp_dep = tmp_dep.merge(k_ref[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
            tmp_dep["kalite_ad"] = tmp_dep["kalite_ad"].fillna("Tanımsız")
            tmp_dep["renk_adi"] = tmp_dep["renk_adi"].fillna("")
            tmp_dep["etiket"] = [
                f"Top #{r_id} | {k_ad} — {r_no} {r_ad}".strip() + f" | {mt:.2f} mt" + (f" [Barkod: {bk}]" if bk else "")
                for r_id, k_ad, r_no, r_ad, mt, bk in zip(
                    tmp_dep["id_int"], tmp_dep["kalite_ad"], tmp_dep["renk_no"],
                    tmp_dep["renk_adi"], tmp_dep["metre_num"], tmp_dep["barkod_temiz"]
                )
            ]
            depoda_hazir_df = tmp_dep.sort_values("id_int", ascending=False).reset_index(drop=True)

    # --- KARTELA / NUMUNE / FİRE METRE DÜŞÜMÜ ---
    with st.expander("✂️ Kartela / Numune Kesimi & Fire Metre Düşümü", expanded=False):
        if depoda_hazir_df.empty:
            st.info("Depoda metre düşümü yapılabilecek top bulunmuyor.")
        else:
            st.caption("Müşteriye kartela/numune kesildiğinde veya boyahane hatası/fire çıktığında topun metresini ve orantılı kilosunu düşer.")
            secilen_kesim_etiket = st.selectbox(
                "Kesim Yapılacak Topu Seçin (Barkod, Renk veya Top No yazarak arayın)",
                options=depoda_hazir_df["etiket"].tolist(),
                index=None,
                placeholder="Örn: #145, Tafta, 5321 veya barkod...",
                key="numune_top_secim"
            )
            if secilen_kesim_etiket:
                sec_row = depoda_hazir_df[depoda_hazir_df["etiket"] == secilen_kesim_etiket].iloc[0]
                mevcut_mt = float(sec_row["metre_num"])
                mevcut_kg = float(sec_row["kg_num"])

                kc1, kc2, kc3 = st.columns([1.2, 1, 1.8])
                with kc1:
                    kesim_turu = st.selectbox(
                        "İşlem Türü",
                        ["Kartela / Numune Kesimi", "Boyahane Hatası / Fire", "Diğer İç Kullanım"],
                        key="numune_kesim_turu"
                    )
                with kc2:
                    dusulecek_mt = st.number_input(
                        f"Düşülecek Metre (Maks: {mevcut_mt:.2f})",
                        min_value=0.05,
                        max_value=max(0.05, mevcut_mt),
                        value=min(1.0, mevcut_mt),
                        step=0.25,
                        format="%.2f",
                        key="numune_dusulecek_mt"
                    )
                with kc3:
                    kesim_aciklama = st.text_input(
                        "Açıklama / Kime Kesildi?",
                        placeholder="Örn: İpekyol kartela talebi, Kenar lekesi fire...",
                        key="numune_kesim_aciklama"
                    )

                kalan_mt = round(max(0.0, mevcut_mt - dusulecek_mt), 2)
                oran = (kalan_mt / mevcut_mt) if mevcut_mt > 0 else 0.0
                kalan_kg = round(mevcut_kg * oran, 2)

                if kalan_mt <= 0.01:
                    st.warning(f"⚠️ Topun tamamı ({mevcut_mt:.2f} mt) düşülecek ve top raftan kaldırılacak (**Sevk Edildi / Tükendi**).")
                else:
                    st.info(f"📏 **İşlem Sonrası Kalan:** **{kalan_mt:.2f} mt**  |  **{kalan_kg:.2f} kg** (Önceki: {mevcut_mt:.2f} mt)")

                if st.button("✂️ Metre Düşümünü Onayla ve Kaydet", type="primary", use_container_width=True, key="btn_numune_dus_kaydet"):
                    with st.spinner("Top metresi güncelleniyor..."):
                        toplar_baslik_kontrol()
                        tum_top_degerler = ws_toplar.get_all_values()
                        t_baslik = tum_top_degerler[0]
                        for k in TOPLAR_KOLONLARI:
                            if k not in t_baslik:
                                t_baslik.append(k)

                        hedef_top_id = str(int(sec_row["id_int"]))
                        tarih_kisa = datetime.now().strftime("%d.%m")
                        not_ek = f"[{tarih_kisa} {kesim_turu} (-{dusulecek_mt:.2f} mt)" + (f": {kesim_aciklama.strip()}" if kesim_aciklama.strip() else "") + f" - {aktif_kullanici}]"

                        guncel_satirlar = [t_baslik]
                        for r in tum_top_degerler[1:]:
                            r_tam = r + [""] * (len(t_baslik) - len(r))
                            if str(r_tam[0]).strip() == hedef_top_id:
                                if kalan_mt <= 0.01:
                                    r_tam[4] = tr_sayi_yaz(0.0)
                                    r_tam[5] = tr_sayi_yaz(0.0)
                                    r_tam[6] = "Sevk Edildi"
                                else:
                                    r_tam[4] = tr_sayi_yaz(kalan_mt)
                                    r_tam[5] = tr_sayi_yaz(kalan_kg)
                                eski_not = str(r_tam[11]).strip()
                                r_tam[11] = f"{eski_not} | {not_ek}".strip(" |")
                            guncel_satirlar.append(r_tam[:len(t_baslik)])

                        ws_toplar.clear()
                        ws_toplar.update("A1", guncel_satirlar, value_input_option="USER_ENTERED")

                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✂️ Top #{hedef_top_id} üzerinden **{dusulecek_mt:.2f} mt** ({kesim_turu}) düşüldü! Kalan: **{kalan_mt:.2f} mt**"
                    st.rerun()

    # --- TOPLU TOP SİLME (YALNIZCA ADMIN) ---
    if admin_mi:
        with st.expander("🗑️ Yanlış Girilen Topları Toplu Sil (Admin)", expanded=False):
            if depoda_hazir_df.empty:
                st.info("Depoda silinebilecek top bulunmuyor.")
            else:
                st.caption("Yanlış veya mükerrer girilen fişlerdeki topları seçerek tek seferde silebilirsiniz. (Sevk edilmiş toplar güvenlik gereği burada listelenmez.)")

                if "toplu_sil_secilen_etiketler" not in st.session_state:
                    st.session_state["toplu_sil_secilen_etiketler"] = []
                gecerli_etiket_set = set(depoda_hazir_df["etiket"].tolist())
                st.session_state["toplu_sil_secilen_etiketler"] = [
                    e for e in st.session_state["toplu_sil_secilen_etiketler"] if e in gecerli_etiket_set
                ]

                hs1, hs2, hs3 = st.columns([1.2, 1.2, 1])
                with hs1:
                    son_kac_adet = st.number_input("Son eklenen kaç top seçilsin?", min_value=1, max_value=min(100, len(depoda_hazir_df)), value=min(5, len(depoda_hazir_df)), step=1, key="toplu_sil_son_n")
                with hs2:
                    st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                    if st.button(f"⚡ Son {int(son_kac_adet)} Topu İşaretle", use_container_width=True, key="btn_son_n_sec"):
                        st.session_state["toplu_sil_secilen_etiketler"] = depoda_hazir_df["etiket"].head(int(son_kac_adet)).tolist()
                        st.rerun()
                with hs3:
                    st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                    if st.button("🧹 Seçimi Temizle", use_container_width=True, key="btn_toplu_sil_temizle"):
                        st.session_state["toplu_sil_secilen_etiketler"] = []
                        st.rerun()

                secilen_sil_etiketler = st.multiselect(
                    "Silinecek Topları Seçin",
                    options=depoda_hazir_df["etiket"].tolist(),
                    key="toplu_sil_secilen_etiketler"
                )

                if secilen_sil_etiketler:
                    silinecek_ozet_df = depoda_hazir_df[depoda_hazir_df["etiket"].isin(secilen_sil_etiketler)]
                    sil_top_say = len(silinecek_ozet_df)
                    sil_top_mt = float(silinecek_ozet_df["metre_num"].sum())
                    sil_top_kg = float(silinecek_ozet_df["kg_num"].sum())

                    st.error(f"⚠️ **Silinecek Seçim:** **{sil_top_say} Top**  |  **{sil_top_mt:.2f} mt**  |  **{sil_top_kg:.2f} kg** (Bu işlem geri alınamaz!)")
                    silme_onayi = st.checkbox(
                        f"⚠️ Seçili {sil_top_say} topu kalıcı olarak silmek istediğime eminim",
                        value=False,
                        key="toplu_sil_onay_chk"
                    )
                    if st.button(f"🗑️ Seçili {sil_top_say} Topu Kalıcı Olarak Sil", type="primary", use_container_width=True, key="btn_toplu_top_sil_onay"):
                        if not silme_onayi:
                            st.warning("⚠️ Silme işlemini tamamlamak için yukarıdaki onay kutucuğunu işaretleyin.")
                        else:
                            silinecek_id_set = {str(int(x)) for x in silinecek_ozet_df["id_int"].tolist()}
                            with st.spinner("Seçili toplar Google Sheets'ten siliniyor..."):
                                toplar_baslik_kontrol()
                                tum_top_degerler = ws_toplar.get_all_values()
                                t_baslik = tum_top_degerler[0]
                                kalan_satirlar = [t_baslik] + [
                                    r for r in tum_top_degerler[1:]
                                    if str(r[0]).strip() not in silinecek_id_set
                                ]
                                ws_toplar.clear()
                                ws_toplar.update("A1", kalan_satirlar, value_input_option="USER_ENTERED")

                            st.session_state["toplu_sil_secilen_etiketler"] = []
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"🗑️ **{sil_top_say} top** ({sil_top_mt:.2f} mt) **{aktif_kullanici}** tarafından kalıcı olarak silindi!"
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
