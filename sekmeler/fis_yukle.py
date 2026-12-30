import streamlit as st
import pandas as pd
from datetime import datetime

from config_db import (
    ws_kartela,
    ws_eslestirme,
    ws_toplar,
    ws_sevkiyat,
    KARTELA_KOLONLARI,
    kolonlari_tamamla,
    toplar_baslik_kontrol,
    sevkiyat_baslik_kontrol,
    tum_verileri_yukle,
    onbellegi_temizle,
    musteri_secici_bileseni,
    yeni_musteri_sisteme_kaydet,
)
from utils import (
    simdi_damga,
    sayi_temizle,
    tr_sayi_yaz,
    tr_kucuk,
    barkod_temizle,
    sonraki_fis_no_getir,
    mukerrer_fis_kontrol,
)
from ai_ocr import fisi_yapay_zeka_ile_oku
from pdf_service import pdf_olustur
from foto_yukleyici import mobil_foto_al


def _sahte_barkodlari_ayikla(toplar_listesi):
    """
    AI fiş üzerindeki parti/lot numarasını tüm satırlara kopyaladıysa veya
    1, 2, 3... gibi top sıra numaralarını barkod sandıysa bunları temizler.
    """
    if not toplar_listesi:
        return toplar_listesi

    temiz_barkodlar = [barkod_temizle(t.get("barkod", "")) for t in toplar_listesi]
    dolu_barkodlar = [b for b in temiz_barkodlar if b]

    if not dolu_barkodlar:
        return toplar_listesi

    sahte_mi = False

    # 1) Birden fazla top varsa ve hepsine birebir aynı numara yazıldıysa (Parti/Kazan/Fiş No)
    if len(dolu_barkodlar) >= 2 and len(set(dolu_barkodlar)) == 1:
        sahte_mi = True

    # 2) Tamamı 1-3 haneli düz rakamlardan oluşuyorsa (Top Sıra No: 1, 2, 3, 4...)
    if all(b.isdigit() and len(b) <= 3 for b in dolu_barkodlar):
        sahte_mi = True

    if sahte_mi:
        for t in toplar_listesi:
            t["barkod"] = ""

    return toplar_listesi


def render_fis_yukle(df_kartela, df_eslestirme, df_toplar, df_sevkiyat, df_musteriler, aktif_kullanici, aktif_sekme):
    st.subheader("📸 Fotoğraftan Çeki Listesi İçeri Al")

    if "fis_uploader_key" not in st.session_state:
        st.session_state["fis_uploader_key"] = 0

    js_foto = mobil_foto_al(
        etiket="🖼️ Galeriden / Dosyadan Seç",
        max_dim=1600,
        quality=0.82,
        max_b64_len=260000,
        key=f"fis_js_{st.session_state['fis_uploader_key']}",
    )

    if js_foto is not None:
        ts_id = js_foto.get("ts")
        if ts_id and st.session_state.get("son_fis_js_ts") != ts_id:
            st.session_state["son_fis_js_ts"] = ts_id
            st.session_state["secili_fis_foto"] = {
                "bytes": js_foto["bytes"],
                "ad": js_foto["name"],
                "boyut_kb": round(len(js_foto["bytes"]) / 1024, 1),
            }
            st.rerun()

    if "secili_fis_foto" in st.session_state:
        foto_bilgi = st.session_state["secili_fis_foto"]
        fc_prev, fc_act = st.columns([1, 2])
        with fc_prev:
            try:
                st.image(foto_bilgi["bytes"], caption=f"{foto_bilgi['ad']} ({foto_bilgi['boyut_kb']} KB)", width="stretch")
            except Exception:
                st.info(f"📎 Seçili dosya: **{foto_bilgi['ad']}** ({foto_bilgi['boyut_kb']} KB)")
        with fc_act:
            if st.button("🔍 Fotoğrafı Oku ve Tabloya Çıkar", type="primary", width="stretch", key="btn_fisi_oku"):
                try:
                    with st.spinner("Yapay zeka fişteki barkod, metre ve kiloları okuyor..."):
                        okunan_veri = fisi_yapay_zeka_ile_oku(foto_bilgi["bytes"])
                        if isinstance(okunan_veri, dict) and "toplar" in okunan_veri:
                            okunan_veri["toplar"] = _sahte_barkodlari_ayikla(okunan_veri["toplar"])
                        st.session_state["okunan_fis"] = okunan_veri
                        st.session_state["fis_editor_rev"] = st.session_state.get("fis_editor_rev", 0) + 1
                except Exception as e:
                    st.error(f"⚠️ Fotoğraf okunurken hata oluştu, tekrar deneyin: {e}")

            if st.button("❌ Seçili Fotoğrafı Kaldır", width="stretch", key="btn_foto_temizle"):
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

        # Fişte barkod yoksa tek tıkla barkod sütununu temizleme imkanı
        if any(barkod_temizle(b) != "" for b in ham_df["barkod"]):
            if st.button("🧹 Barkod Sütununu Temizle (Bu Fişte Barkod Yok)", key="btn_fis_barkod_sil"):
                for t in st.session_state["okunan_fis"].get("toplar", []):
                    t["barkod"] = ""
                st.session_state["fis_editor_rev"] = st.session_state.get("fis_editor_rev", 0) + 1
                st.rerun()

        editor_rev = st.session_state.get("fis_editor_rev", 0)
        toplar_edit = st.data_editor(
            ham_df,
            num_rows="dynamic",
            width="stretch",
            key=f"fis_toplar_editor_{editor_rev}",
            column_config={
                "barkod": st.column_config.TextColumn("Barkod No"),
                "metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", step=0.1),
                "kg": st.column_config.NumberColumn("Kilo (kg)", format="%.2f", step=0.1),
            }
        )

        # Mükerrer kontrolünde aynı boyahane dışındaki kısa numaraların yanlış çakışmasını önle
        df_toplar_kontrol = df_toplar.copy()
        if not df_toplar_kontrol.empty and "boyahane" in df_toplar_kontrol.columns and b_ad.strip():
            hedef_b_norm = tr_kucuk(b_ad.strip())
            df_toplar_kontrol = df_toplar_kontrol[
                df_toplar_kontrol["boyahane"].astype(str).apply(lambda x: tr_kucuk(x.strip()) == hedef_b_norm)
            ].copy()

        sistemde_var_olanlar, tablo_tekrarlar, barkodsuz_ayni = mukerrer_fis_kontrol(
            df_toplar_kontrol, toplar_edit, b_ad, b_kod
        )
        mukerrer_durumu_var = bool(sistemde_var_olanlar or tablo_tekrarlar or barkodsuz_ayni)
        mukerrer_onay_verildi = True

        if mukerrer_durumu_var:
            uyari_parcalari = []
            if sistemde_var_olanlar:
                cakisan_ozet = ", ".join([
                    f"{x['barkod']} (Top #{x['id']} - {x['durum']}" + (f" / Ekleyen: {x['ekleyen']}" if x['ekleyen'] else "") + ")"
                    for x in sistemde_var_olanlar[:8]
                ])
                ek_not = f" ve {len(sistemde_var_olanlar) - 8} top daha" if len(sistemde_var_olanlar) > 8 else ""
                uyari_parcalari.append(f"Bu fişteki **{len(sistemde_var_olanlar)} barkod** **{b_ad}** kayıtlarında daha önce eklenmiş görünüyor ({cakisan_ozet}{ek_not}).")
            if tablo_tekrarlar:
                uyari_parcalari.append(f"Aynı barkod bu listede birden fazla kez geçiyor: **{', '.join(tablo_tekrarlar)}**.")
            if barkodsuz_ayni:
                uyari_parcalari.append(f"**{b_ad}** ({b_kod}) için birebir aynı metre listesine sahip bir fiş zaten sisteme girilmiş.")

            st.warning("⚠️ **Mükerrer Fiş / Top Uyarısı:** " + " ".join(uyari_parcalari))
            mukerrer_onay_verildi = st.checkbox(
                "⚠️ Mükerrer kayda rağmen bu fişi yine de sisteme eklemek istediğime eminim",
                value=False,
                key="mukerrer_fis_onay_chk"
            )

        toplam_mt = float(pd.to_numeric(toplar_edit["metre"], errors="coerce").fillna(0).sum())
        toplam_kg = float(pd.to_numeric(toplar_edit["kg"], errors="coerce").fillna(0).sum())
        barkodlu_sayisi = sum(1 for b in toplar_edit["barkod"] if barkod_temizle(b) != "")
        st.write(f"**Toplam:** {len(toplar_edit)} Top ({barkodlu_sayisi} Barkodlu)  |  **{toplam_mt:.2f} mt**  |  **{toplam_kg:.2f} kg**  |  👤 **İşlemi Yapan:** {aktif_kullanici}")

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
        if st.button(buton_etiketi, type="primary", width="stretch"):
            if mukerrer_durumu_var and not mukerrer_onay_verildi:
                st.warning("⚠️ Bu fişte mükerrer kayıt uyarısı var. Devam etmek için tablonun hemen altındaki **'eminim'** onay kutucuğunu işaretleyin.")
            elif not secili_renk_no:
                st.error("Lütfen bir Kartela Renk No belirleyin.")
            elif islem_yonu.startswith("🚚") and not direkt_firma:
                st.error("Doğrudan sevkiyat için Müşteri / Firma seçmeli veya yazmalısınız.")
            else:
                onbellegi_temizle()
                guncel_toplar_db = tum_verileri_yukle()["toplar"]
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
                        if yeni_musteri_sisteme_kaydet(df_musteriler, direkt_firma, direkt_musteri_detay, aktif_kullanici):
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
                                barkod_val, aktif_kullanici, zaman_damgasi,
                                raf_temiz, not_temiz
                            ])
                            if islem_yonu.startswith("🚚"):
                                son_svk_id += 1
                                yeni_svk_satirlari.append([son_svk_id, direkt_fis_no.strip(), tarih, direkt_firma, secili_renk_no, tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), son_id, aktif_kullanici, zaman_damgasi])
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
                    st.session_state["basari_mesaji"] = f"🚚 {eklenen_sayisi} Top ({toplam_mt:.2f} mt) **{aktif_kullanici}** tarafından doğrudan '{direkt_firma}' firmasına (Fiş No: {direkt_fis_no.strip()}) sevk edildi!{yeni_musteri_eklendi_notu}"
                else:
                    yer_bilgisi = ""
                    if raf_temiz or not_temiz:
                        yer_parcalar = [p for p in [f"Raf: {raf_temiz}" if raf_temiz else "", not_temiz] if p]
                        yer_bilgisi = f" — 📍 {' | '.join(yer_parcalar)}"
                    st.session_state["basari_mesaji"] = f"✅ **{aktif_kullanici}** tarafından stoğa aktarıldı! ({eklenen_sayisi} Top | {toplam_mt:.2f} mt | {toplam_kg:.2f} kg){yer_bilgisi}"
                st.rerun()
