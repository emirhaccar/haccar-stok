import base64
import difflib
import re
import streamlit as st
import streamlit.components.v1 as components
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

try:
    from utils import akilli_kalite_eslestir
except ImportError:
    def akilli_kalite_eslestir(gelen_kalite, sistem_kalite_listesi, esik=0.78):
        ham = " ".join(str(gelen_kalite or "").strip().split())
        if not ham:
            return "", False
        gecerli = []
        gorulen = set()
        for sk in (sistem_kalite_listesi or []):
            s = " ".join(str(sk or "").strip().split())
            if s and tr_kucuk(s) not in gorulen:
                gorulen.add(tr_kucuk(s))
                gecerli.append(s)
        if not gecerli:
            return ham, False
        for sk in gecerli:
            if tr_kucuk(sk) == tr_kucuk(ham):
                return sk, True

        def _kok(metin):
            tr_map = str.maketrans("çğıöşüâîû", "cgiosuaiu")
            s = re.sub(r"[^\w\s]", " ", tr_kucuk(metin).translate(tr_map))
            ekler = ("likli", "luklu", "lari", "leri", "siz", "suz", "lik", "luk", "lar", "ler", "li", "lu")
            parcalar = []
            for w in s.split():
                for ek in ekler:
                    if w.endswith(ek) and len(w) - len(ek) >= 3:
                        w = w[: -len(ek)]
                        break
                parcalar.append(w)
            return " ".join(parcalar)

        ham_k = _kok(ham)
        en_iyi, en_skor = ham, 0.0
        for sk in gecerli:
            sk_k = _kok(sk)
            if ham_k and sk_k == ham_k:
                return sk, True
            skor = max(
                difflib.SequenceMatcher(None, tr_kucuk(ham), tr_kucuk(sk)).ratio(),
                difflib.SequenceMatcher(None, ham_k, sk_k).ratio() if (ham_k and sk_k) else 0.0,
            )
            if skor > en_skor:
                en_skor, en_iyi = skor, sk
        return (en_iyi, True) if en_skor >= esik else (ham, False)

from ai_ocr import fisi_yapay_zeka_ile_oku
from pdf_service import pdf_olustur, pdf_direkt_ac_butonu_ciz
from email_service import ceki_listesi_otomatik_mail_gonder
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

    if len(dolu_barkodlar) >= 2 and len(set(dolu_barkodlar)) == 1:
        sahte_mi = True

    if all(b.isdigit() and len(b) <= 3 for b in dolu_barkodlar):
        sahte_mi = True

    if sahte_mi:
        for t in toplar_listesi:
            t["barkod"] = ""

    return toplar_listesi


def _pdf_ekranda_goster(pdf_bytes, dosya_adi):
    """PDF'i sayfa içinde iframe ile açar ve mobil tarayıcılar için tam ekran açma butonu sunar."""
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi, key_suffix="fis_onizleme_tam")
    html_iframe = f"""
    <div style="border:1px solid #cbd5e1; border-radius:10px; overflow:hidden; margin-top:8px; background:#f8fafc;">
        <iframe src="data:application/pdf;base64,{b64_pdf}#toolbar=1&navpanes=0"
                width="100%" height="560px" style="border:none; display:block;"></iframe>
    </div>
    """
    components.html(html_iframe, height=580)


def _kayitli_musteri_eposta_bul(df_musteriler, firma_adi, detay_dict):
    detay_mail = str((detay_dict or {}).get("eposta", "")).strip()
    if detay_mail:
        return detay_mail
    if firma_adi and not df_musteriler.empty and "eposta" in df_musteriler.columns and "firma_adi" in df_musteriler.columns:
        hedef_norm = tr_kucuk(str(firma_adi).strip())
        eslesen = df_musteriler[df_musteriler["firma_adi"].astype(str).apply(lambda x: tr_kucuk(x.strip()) == hedef_norm)]
        if not eslesen.empty:
            return str(eslesen.iloc[0]["eposta"]).strip()
    return ""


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
            st.session_state.pop("direkt_svk_onizleme", None)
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
                        st.session_state.pop("direkt_svk_onizleme", None)
                except Exception as e:
                    st.error(f"⚠️ Fotoğraf okunurken hata oluştu, tekrar deneyin: {e}")

            if st.button("❌ Seçili Fotoğrafı Kaldır", width="stretch", key="btn_foto_temizle"):
                st.session_state.pop("secili_fis_foto", None)
                st.session_state.pop("okunan_fis", None)
                st.session_state.pop("direkt_svk_onizleme", None)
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

        # --- AKILLI KALİTE ADI EŞLEŞTİRME & ONAY ---
        sistem_kaliteler = (
            df_kartela["kalite_ad"].dropna().astype(str).tolist()
            if (not df_kartela.empty and "kalite_ad" in df_kartela.columns)
            else []
        )
        onerilen_kalite, kalite_eslesti = akilli_kalite_eslestir(okunan_kumas, sistem_kaliteler)
        onayli_kumas_adi = okunan_kumas.strip()

        if okunan_kumas.strip() and kalite_eslesti:
            if tr_kucuk(onerilen_kalite) == tr_kucuk(okunan_kumas.strip()):
                onayli_kumas_adi = onerilen_kalite
            else:
                with st.container(border=True):
                    st.info(
                        f"🔄 **Kalite Adı Eşleştirme Onayı:** Boyahane fişinde **`{okunan_kumas.strip()}`** yazıyor; "
                        f"sistemimizde buna benzer **`{onerilen_kalite}`** kalitesi kayıtlı."
                    )
                    kalite_tercih = st.radio(
                        "Hangi kalite adıyla devam edilsin?",
                        [
                            f"✅ Sistemdeki isme düzelt: '{onerilen_kalite}'",
                            f"📝 Boyahanenin yazdığı gibi bırak: '{okunan_kumas.strip()}'",
                        ],
                        horizontal=True,
                        key=f"kalite_onay_radio_{tr_kucuk(okunan_kumas.strip())}_{tr_kucuk(onerilen_kalite)}",
                    )
                    onayli_kumas_adi = onerilen_kalite if kalite_tercih.startswith("✅") else okunan_kumas.strip()

        eslesen = df_eslestirme[(df_eslestirme["boyahane"] == b_ad) & (df_eslestirme["boyahane_kodu"] == b_kod)]
        secili_renk_no, yeni_k_ad, yeni_r_ad = None, onayli_kumas_adi, ""
        if not eslesen.empty:
            secili_renk_no = str(eslesen.iloc[0]["renk_no"])
            st.info(f"✅ Otomatik Eşleşti → Bizim Kartela Renk No: **{secili_renk_no}**")
        else:
            st.warning(f"⚠️ `{b_kod}` kodu sistemde kayıtlı değil. Hangi Kartela Renk No'ya ait olduğunu seçin veya yeni açın:")
            secenek = st.radio("Kartela Seçimi", ["Mevcut Karteladan Seç", "Yeni Kartela Renk No Aç"], horizontal=True)
            if secenek == "Mevcut Karteladan Seç" and not df_kartela.empty:
                kartela_sirali = df_kartela.copy()
                if onayli_kumas_adi:
                    kartela_sirali["_oncelik"] = kartela_sirali["kalite_ad"].astype(str).apply(
                        lambda k: 0 if tr_kucuk(k.strip()) == tr_kucuk(onayli_kumas_adi) else 1
                    )
                    kartela_sirali = kartela_sirali.sort_values(by=["_oncelik", "renk_no"], kind="stable")
                liste = (
                    kartela_sirali["renk_no"].astype(str)
                    + " - "
                    + kartela_sirali["kalite_ad"].astype(str)
                    + " ("
                    + kartela_sirali["renk_adi"].astype(str)
                    + ")"
                )
                secili_renk_no = st.selectbox("Kartela Seç", liste).split(" - ")[0]
            else:
                c1, c2, c3 = st.columns(3)
                with c1:
                    yeni_r_no = st.text_input("Bizim Renk No (Örn: 5321)")
                with c2:
                    kalite_input_key = f"yeni_kalite_input_{tr_kucuk(onayli_kumas_adi)}"
                    yeni_k_ad = st.text_input("Kalite Adı", value=onayli_kumas_adi, key=kalite_input_key)
                with c3:
                    yeni_r_ad = st.text_input("Renk Adı (Opsiyonel)")
                secili_renk_no = yeni_r_no.strip()

        ham_df = pd.DataFrame(fis.get("toplar", []))
        if "barkod" not in ham_df.columns:
            ham_df["barkod"] = ""
        if "metre" not in ham_df.columns:
            ham_df["metre"] = 0.0
        if "kg" not in ham_df.columns:
            ham_df["kg"] = 0.0
        ham_df = ham_df[["barkod", "metre", "kg"]]

        if any(barkod_temizle(b) != "" for b in ham_df["barkod"]):
            if st.button("🧹 Barkod Sütununu Temizle (Bu Fişte Barkod Yok)", key="btn_fis_barkod_sil"):
                for t in st.session_state["okunan_fis"].get("toplar", []):
                    t["barkod"] = ""
                st.session_state["fis_editor_rev"] = st.session_state.get("fis_editor_rev", 0) + 1
                st.session_state.pop("direkt_svk_onizleme", None)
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
            st.session_state.pop("direkt_svk_onizleme", None)
            rc1, rc2 = st.columns([1, 2])
            with rc1:
                depo_raf_no = st.text_input("🗄️ Raf Numarası", placeholder="Örn: A-12, Raf 3...", key="fis_depo_raf")
            with rc2:
                depo_konum_notu = st.text_input("🪵 Palet / Konum Notu (Rafta değilse)", placeholder="Örn: Palet 2 üzeri, Giriş sağ palet...", key="fis_depo_not")

            if st.button("✅ Onayla ve Stoğa Aktar", type="primary", width="stretch", key="btn_fis_depoya_al"):
                if mukerrer_durumu_var and not mukerrer_onay_verildi:
                    st.warning("⚠️ Bu fişte mükerrer kayıt uyarısı var. Devam etmek için tablonun hemen altındaki **'eminim'** onay kutucuğunu işaretleyin.")
                elif not secili_renk_no:
                    st.error("Lütfen bir Kartela Renk No belirleyin.")
                else:
                    onbellegi_temizle()
                    guncel_toplar_db = tum_verileri_yukle()["toplar"]
                    with st.spinner("Google Sheets'e işleniyor..."):
                        toplar_baslik_kontrol()
                        kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                        if df_kartela.empty or secili_renk_no not in df_kartela["renk_no"].astype(str).values:
                            ws_kartela.append_row([secili_renk_no, yeni_k_ad, yeni_r_ad, ""], value_input_option="USER_ENTERED")
                        if eslesen.empty:
                            ws_eslestirme.append_row([b_ad, b_kod, secili_renk_no], value_input_option="USER_ENTERED")

                        son_id = int(pd.to_numeric(guncel_toplar_db["id"]).max()) if not guncel_toplar_db.empty else 0
                        zaman_damgasi = simdi_damga()
                        yeni_top_satirlari = []
                        eklenen_sayisi = 0
                        raf_temiz = str(depo_raf_no or "").strip()
                        not_temiz = str(depo_konum_notu or "").strip()

                        for _, r in toplar_edit.iterrows():
                            mt_val, kg_val, barkod_val = sayi_temizle(r["metre"]), sayi_temizle(r["kg"]), barkod_temizle(r.get("barkod", ""))
                            if mt_val > 0:
                                son_id += 1
                                eklenen_sayisi += 1
                                yeni_top_satirlari.append([
                                    son_id, secili_renk_no, b_ad, b_kod,
                                    tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), "Depoda",
                                    barkod_val, aktif_kullanici, zaman_damgasi,
                                    raf_temiz, not_temiz
                                ])
                        ws_toplar.append_rows(yeni_top_satirlari, value_input_option="USER_ENTERED")

                    onbellegi_temizle()
                    st.session_state.pop("okunan_fis", None)
                    st.session_state.pop("secili_fis_foto", None)
                    st.session_state["fis_uploader_key"] += 1
                    yer_bilgisi = ""
                    if raf_temiz or not_temiz:
                        yer_parcalar = [p for p in [f"Raf: {raf_temiz}" if raf_temiz else "", not_temiz] if p]
                        yer_bilgisi = f" — 📍 {' | '.join(yer_parcalar)}"
                    st.session_state["basari_mesaji"] = f"✅ **{aktif_kullanici}** tarafından stoğa aktarıldı! ({eklenen_sayisi} Top | {toplam_mt:.2f} mt | {toplam_kg:.2f} kg){yer_bilgisi}"
                    st.rerun()

        else:
            # ------------------------------------------------------------------
            # DOĞRUDAN MÜŞTERİYE SEVK (2 AŞAMALI: PDF ÖNİZLE -> ONAYLA & MAİL AT)
            # ------------------------------------------------------------------
            dc1, dc2, dc3 = st.columns([2, 1, 1.5])
            with dc1:
                direkt_firma, yeni_musteri_mi, direkt_musteri_detay = musteri_secici_bileseni(df_musteriler, df_sevkiyat, "direkt", "Müşteri / Firma Seçin veya Adını Yazın")
            with dc2:
                direkt_fis_no = st.text_input("Sevkiyat Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="direkt_fis")
            with dc3:
                direkt_ambar = st.text_input("Ambar / Nakliyeci Adı", placeholder="Örn: Bursa Anadolu Ambarı...", key="direkt_ambar")

            kayitli_eposta = _kayitli_musteri_eposta_bul(df_musteriler, direkt_firma, direkt_musteri_detay)
            musteri_secim_anahtari = f"{tr_kucuk(str(direkt_firma or '').strip())}_{tr_kucuk(kayitli_eposta)}"
            if st.session_state.get("direkt_son_musteri_anahtari") != musteri_secim_anahtari:
                st.session_state["direkt_son_musteri_anahtari"] = musteri_secim_anahtari
                st.session_state["direkt_musteri_eposta_input"] = kayitli_eposta

            direkt_eposta_girilen = st.text_input(
                "📧 Müşteri E-Posta Adresi (Çeki Listesi Gönderimi İçin)",
                placeholder="Sistemde kayıtlı değilse müşteri e-posta adresini buraya yazın (Örn: muhasebe@firma.com)...",
                key="direkt_musteri_eposta_input",
            ).strip()

            if st.button("👁️ Çeki Listesini Oluştur ve Önizle", type="primary", width="stretch", key="btn_direkt_pdf_onizle"):
                if mukerrer_durumu_var and not mukerrer_onay_verildi:
                    st.warning("⚠️ Bu fişte mükerrer kayıt uyarısı var. Devam etmek için tablonun hemen altındaki **'eminim'** onay kutucuğunu işaretleyin.")
                elif not secili_renk_no:
                    st.error("Lütfen bir Kartela Renk No belirleyin.")
                elif not direkt_firma:
                    st.error("Doğrudan sevkiyat için Müşteri / Firma seçmeli veya yazmalısınız.")
                else:
                    if df_kartela.empty or secili_renk_no not in df_kartela["renk_no"].astype(str).values:
                        kalite_adi_onizleme, renk_adi_onizleme = yeni_k_ad, yeni_r_ad
                    else:
                        k_satir = df_kartela[df_kartela["renk_no"].astype(str) == str(secili_renk_no)].iloc[0]
                        kalite_adi_onizleme, renk_adi_onizleme = str(k_satir["kalite_ad"]), str(k_satir["renk_adi"])

                    onizleme_satirlari = []
                    for _, r in toplar_edit.iterrows():
                        mt_val = sayi_temizle(r["metre"])
                        kg_val = sayi_temizle(r["kg"])
                        barkod_val = barkod_temizle(r.get("barkod", ""))
                        if mt_val > 0:
                            onizleme_satirlari.append({
                                "Barkod": barkod_val,
                                "Kalite Adı": kalite_adi_onizleme,
                                "Renk No": str(secili_renk_no),
                                "Renk Adı": renk_adi_onizleme,
                                "Metre (mt)": mt_val,
                                "Kilo (kg)": kg_val,
                            })

                    if not onizleme_satirlari:
                        st.error("⚠️ En az 1 top için 0'dan büyük bir Metre değeri girmelisiniz.")
                    else:
                        tarih_bugun = datetime.now().strftime("%d.%m.%Y")
                        ceki_df_onizleme = pd.DataFrame(onizleme_satirlari)
                        pdf_bytes_onizleme = pdf_olustur(ceki_df_onizleme, direkt_fis_no.strip(), direkt_firma, tarih_bugun)
                        guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in direkt_firma]).strip()
                        dosya_adi_onizleme = f"Ceki_Listesi_{direkt_fis_no.strip()}_{guvenli_f}.pdf"

                        guncel_musteri_detay = dict(direkt_musteri_detay or {})
                        if direkt_eposta_girilen:
                            guncel_musteri_detay["eposta"] = direkt_eposta_girilen

                        st.session_state["direkt_svk_onizleme"] = {
                            "fis_no": direkt_fis_no.strip(),
                            "firma": direkt_firma,
                            "musteri_detay": guncel_musteri_detay,
                            "musteri_eposta": direkt_eposta_girilen,
                            "ambar": direkt_ambar.strip(),
                            "tarih": tarih_bugun,
                            "kalite_adi": kalite_adi_onizleme,
                            "renk_adi": renk_adi_onizleme,
                            "renk_no": str(secili_renk_no),
                            "b_ad": b_ad,
                            "b_kod": b_kod,
                            "eslesen_bos_mu": eslesen.empty,
                            "satirlar": onizleme_satirlari,
                            "pdf_bytes": pdf_bytes_onizleme,
                            "dosya_adi": dosya_adi_onizleme,
                        }
                        st.rerun()

            if "direkt_svk_onizleme" in st.session_state:
                oniz = st.session_state["direkt_svk_onizleme"]
                st.markdown("---")
                with st.container(border=True):
                    st.markdown("#### 📄 Çeki Listesi PDF Önizleme & Son Onay")
                    eposta_gosterim = oniz["musteri_eposta"] if oniz["musteri_eposta"] else "E-posta girilmedi (Yalnızca muhasebeye gider)"
                    st.info(
                        f"**Müşteri:** {oniz['firma']}  |  **Fiş No:** {oniz['fis_no']}  |  "
                        f"**Toplam:** {len(oniz['satirlar'])} Top / {sum(x['Metre (mt)'] for x in oniz['satirlar']):.2f} mt\n\n"
                        f"📧 **Mail Alıcısı:** {eposta_gosterim} + Muhasebe"
                    )

                    _pdf_ekranda_goster(oniz["pdf_bytes"], oniz["dosya_adi"])

                    onay_c1, onay_c2 = st.columns([2, 1])
                    with onay_c1:
                        nihai_onay_basildi = st.button(
                            "✅ Onayla, Kaydet ve Mail Gönder",
                            type="primary",
                            use_container_width=True,
                            key="btn_direkt_nihai_onay_mail",
                        )
                    with onay_c2:
                        iptal_onizleme_basildi = st.button(
                            "↩️ Düzenlemeye Dön",
                            use_container_width=True,
                            key="btn_direkt_onizleme_geri",
                        )

                    if iptal_onizleme_basildi:
                        st.session_state.pop("direkt_svk_onizleme", None)
                        st.rerun()

                    if nihai_onay_basildi:
                        onbellegi_temizle()
                        guncel_toplar_db = tum_verileri_yukle()["toplar"]
                        yeni_musteri_eklendi_notu = ""

                        with st.spinner("Sevkiyat kaydediliyor, müşteriye ve muhasebeye mail gönderiliyor..."):
                            toplar_baslik_kontrol()
                            sevkiyat_baslik_kontrol()
                            kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)

                            if df_kartela.empty or oniz["renk_no"] not in df_kartela["renk_no"].astype(str).values:
                                ws_kartela.append_row([oniz["renk_no"], oniz["kalite_adi"], oniz["renk_adi"], ""], value_input_option="USER_ENTERED")

                            if oniz["eslesen_bos_mu"]:
                                ws_eslestirme.append_row([oniz["b_ad"], oniz["b_kod"], oniz["renk_no"]], value_input_option="USER_ENTERED")

                            if yeni_musteri_sisteme_kaydet(df_musteriler, oniz["firma"], oniz["musteri_detay"], aktif_kullanici):
                                yeni_musteri_eklendi_notu = f" (🆕 '{oniz['firma']}' yeni müşteri olarak sisteme eklendi!)"

                            son_id = int(pd.to_numeric(guncel_toplar_db["id"]).max()) if not guncel_toplar_db.empty else 0
                            son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                            zaman_damgasi = simdi_damga()

                            yeni_top_satirlari, yeni_svk_satirlari = [], []
                            for s in oniz["satirlar"]:
                                son_id += 1
                                son_svk_id += 1
                                mt_val = float(s["Metre (mt)"])
                                kg_val = float(s["Kilo (kg)"])
                                barkod_val = str(s["Barkod"])

                                yeni_top_satirlari.append([
                                    son_id, oniz["renk_no"], oniz["b_ad"], oniz["b_kod"],
                                    tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val), "Sevk Edildi",
                                    barkod_val, aktif_kullanici, zaman_damgasi,
                                    "", ""
                                ])
                                yeni_svk_satirlari.append([
                                    son_svk_id, oniz["fis_no"], oniz["tarih"], oniz["firma"],
                                    oniz["renk_no"], tr_sayi_yaz(mt_val), tr_sayi_yaz(kg_val),
                                    son_id, aktif_kullanici, zaman_damgasi
                                ])

                            ws_toplar.append_rows(yeni_top_satirlari, value_input_option="USER_ENTERED")
                            ws_sevkiyat.append_rows(yeni_svk_satirlari, value_input_option="USER_ENTERED")

                            toplam_svk_mt = sum(float(x["Metre (mt)"]) for x in oniz["satirlar"])
                            toplam_svk_kg = sum(float(x["Kilo (kg)"]) for x in oniz["satirlar"])

                            mail_ok, mail_bilgi = ceki_listesi_otomatik_mail_gonder(
                                musteri_eposta=oniz["musteri_eposta"],
                                firma_adi=oniz["firma"],
                                fis_no=oniz["fis_no"],
                                tarih=oniz["tarih"],
                                top_sayisi=len(oniz["satirlar"]),
                                toplam_mt=toplam_svk_mt,
                                toplam_kg=toplam_svk_kg,
                                pdf_bytes=oniz["pdf_bytes"],
                                dosya_adi=oniz["dosya_adi"],
                                ambar_adi=oniz["ambar"],
                            )

                        onbellegi_temizle()
                        st.session_state.pop("direkt_svk_onizleme", None)
                        st.session_state.pop("okunan_fis", None)
                        st.session_state.pop("secili_fis_foto", None)
                        st.session_state["fis_uploader_key"] += 1

                        st.session_state["son_sevkiyat_wa"] = {
                            "sekme": aktif_sekme,
                            "fis_no": oniz["fis_no"],
                            "firma": oniz["firma"],
                            "telefon": oniz["musteri_detay"].get("telefon", ""),
                            "ambar": oniz["ambar"],
                            "top_sayisi": len(oniz["satirlar"]),
                            "toplam_mt": toplam_svk_mt,
                            "pdf_bytes": oniz["pdf_bytes"],
                            "dosya_adi": oniz["dosya_adi"],
                        }
                        mail_ozet_notu = f" | 📧 {mail_bilgi}" if mail_ok else f" | ⚠️ {mail_bilgi}"
                        st.session_state["basari_mesaji"] = (
                            f"🚚 {len(oniz['satirlar'])} Top ({toplam_svk_mt:.2f} mt) **{aktif_kullanici}** tarafından "
                            f"doğrudan '{oniz['firma']}' firmasına (Fiş No: {oniz['fis_no']}) sevk edildi!{yeni_musteri_eklendi_notu}{mail_ozet_notu}"
                        )
                        st.rerun()
