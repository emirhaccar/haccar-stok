import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import hashlib
import json
import re
import urllib.parse

from config_db import (
    ws_musteriler,
    ws_katalog_giris,
    MUSTERI_KOLONLARI,
    KATALOG_GIRIS_KOLONLARI,
    kolonlari_tamamla,
    tum_verileri_yukle,
    drive_gorsel_bytes_getir,
    onbellegi_temizle,
)
from utils import (
    simdi_damga,
    sayi_temizle,
    tr_kucuk,
    metin_hucre_temizle,
)
from pdf_service import sabit_logo_yol_getir


def _tel_sadece_rakam(tel_raw):
    return re.sub(r"\D", "", str(tel_raw or ""))


def _tel_whatsapp_format(tel_raw):
    rakamlar = _tel_sadece_rakam(tel_raw)
    if not rakamlar:
        return ""
    if rakamlar.startswith("0") and len(rakamlar) == 11:
        return "9" + rakamlar
    if len(rakamlar) == 10 and rakamlar.startswith("5"):
        return "90" + rakamlar
    return rakamlar


def sifre_ozetle(sifre_ham):
    temiz = metin_hucre_temizle(sifre_ham)
    return "sha256:" + hashlib.sha256(("HCR_SALT_2026_" + temiz).encode("utf-8")).hexdigest()


def sifre_dogrula(girilen_sifre, kayitli_deger):
    kayitli = metin_hucre_temizle(kayitli_deger)
    if not kayitli:
        return False
    if kayitli.startswith("sha256:"):
        return sifre_ozetle(girilen_sifre) == kayitli
    return metin_hucre_temizle(girilen_sifre) == kayitli


def katalog_giris_kaydet(firma_girilen, tel_girilen, durum_metni):
    try:
        kolonlari_tamamla(ws_katalog_giris, KATALOG_GIRIS_KOLONLARI)
        mevcut = ws_katalog_giris.get_all_values()
        son_id = 0
        if len(mevcut) > 1:
            idler = [int(r[0]) for r in mevcut[1:] if r and str(r[0]).strip().isdigit()]
            son_id = max(idler) if idler else 0
        ws_katalog_giris.append_row([
            son_id + 1,
            simdi_damga(),
            metin_hucre_temizle(firma_girilen),
            metin_hucre_temizle(tel_girilen),
            durum_metni
        ], value_input_option="USER_ENTERED")
    except Exception:
        pass


def musteri_kayit_bul(df_musteriler, girilen_firma, girilen_tel):
    if df_musteriler.empty:
        return None
    tel_hedef = _tel_sadece_rakam(girilen_tel)
    firma_hedef = tr_kucuk(metin_hucre_temizle(girilen_firma))
    if len(tel_hedef) < 10:
        return None

    for idx, row in df_musteriler.iterrows():
        kayitli_tel = _tel_sadece_rakam(row.get("telefon", ""))
        kayitli_firma = tr_kucuk(metin_hucre_temizle(row.get("firma_adi", "")))
        if not kayitli_tel:
            continue
        tel_uyumlu = (kayitli_tel == tel_hedef) or (kayitli_tel.endswith(tel_hedef) and len(tel_hedef) >= 10) or (tel_hedef.endswith(kayitli_tel) and len(kayitli_tel) >= 10)
        firma_uyumlu = bool(firma_hedef and kayitli_firma and ((firma_hedef in kayitli_firma) or (kayitli_firma in firma_hedef)))
        if tel_uyumlu and firma_uyumlu:
            return {
                "satir_no": idx + 2,
                "firma_adi": metin_hucre_temizle(row.get("firma_adi", "")),
                "telefon": metin_hucre_temizle(row.get("telefon", "")),
                "portal_sifre": metin_hucre_temizle(row.get("portal_sifre", "")),
                "portal_durum": metin_hucre_temizle(row.get("portal_durum", "")),
            }

    for idx, row in df_musteriler.iterrows():
        kayitli_tel = _tel_sadece_rakam(row.get("telefon", ""))
        if not kayitli_tel:
            continue
        tel_uyumlu = (kayitli_tel == tel_hedef) or (kayitli_tel.endswith(tel_hedef) and len(tel_hedef) >= 10) or (tel_hedef.endswith(kayitli_tel) and len(kayitli_tel) >= 10)
        if tel_uyumlu:
            return {
                "satir_no": idx + 2,
                "firma_adi": metin_hucre_temizle(row.get("firma_adi", "")),
                "telefon": metin_hucre_temizle(row.get("telefon", "")),
                "portal_sifre": metin_hucre_temizle(row.get("portal_sifre", "")),
                "portal_durum": metin_hucre_temizle(row.get("portal_durum", "")),
            }
    return None


def musteri_onay_basvurusu_kaydet(mevcut_kayit, firma_girilen, tel_girilen, sifre_ham):
    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
    sifre_hash = sifre_ozetle(sifre_ham)
    sifre_col = MUSTERI_KOLONLARI.index("portal_sifre") + 1
    durum_col = MUSTERI_KOLONLARI.index("portal_durum") + 1

    if mevcut_kayit is not None:
        satir_no = mevcut_kayit["satir_no"]
        ws_musteriler.update_cell(satir_no, sifre_col, sifre_hash)
        ws_musteriler.update_cell(satir_no, durum_col, "Onay Bekliyor")
    else:
        yeni_satir = [""] * len(MUSTERI_KOLONLARI)
        yeni_satir[MUSTERI_KOLONLARI.index("firma_adi")] = metin_hucre_temizle(firma_girilen)
        yeni_satir[MUSTERI_KOLONLARI.index("telefon")] = metin_hucre_temizle(tel_girilen)
        yeni_satir[MUSTERI_KOLONLARI.index("not")] = f"Katalog başvurusu ({simdi_damga()})"
        yeni_satir[MUSTERI_KOLONLARI.index("portal_sifre")] = sifre_hash
        yeni_satir[MUSTERI_KOLONLARI.index("portal_durum")] = "Onay Bekliyor"
        ws_musteriler.append_row(yeni_satir, value_input_option="USER_ENTERED")


def whatsapp_iletisim_butonu_ciz(mesaj_metni, hedef_tel_raw="", buton_etiketi="📲 WhatsApp ile İletişime Geç", key_suffix="wa_iletisim"):
    wa_numara = _tel_whatsapp_format(hedef_tel_raw)
    encoded_text = urllib.parse.quote(mesaj_metni)
    if wa_numara:
        wa_url = f"https://wa.me/{wa_numara}?text={encoded_text}"
    else:
        wa_url = f"https://wa.me/?text={encoded_text}"

    guvenli_url = json.dumps(wa_url)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:42px; background:#25D366; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#1ebe5d; }}
    </style></head><body>
    <button id="btnWaIl_{key_suffix}" type="button">{buton_etiketi}</button>
    <script>
        document.getElementById("btnWaIl_{key_suffix}").addEventListener("click", () => {{
            window.open({guvenli_url}, "_blank");
        }});
    </script>
    </body></html>
    """
    components.html(html_kod, height=44)


def musteri_katalog_portali_ciz():
    veriler = tum_verileri_yukle()
    df_kartela = veriler["kartela"].copy()
    df_toplar = veriler["toplar"].copy()
    df_musteriler = veriler["musteriler"].copy()

    logo_yol = sabit_logo_yol_getir()
    ust_c1, ust_c2 = st.columns([1, 4])
    with ust_c1:
        if logo_yol:
            st.image(logo_yol, width=165)
    with ust_c2:
        st.title("HACCAR TEKSTİL — Canlı Hazır Stok Kataloğu")
        st.caption("Depomuzdaki anlık hazır kumaş renklerini inceleyebilir, beğendiğiniz renkler için doğrudan bizimle iletişime geçebilirsiniz.")

    st.markdown("---")

    if not st.session_state.get("musteri_katalog_giris_ok", False):
        hatali_sayac = int(st.session_state.get("katalog_hatali_deneme", 0))
        _, c_mid, _ = st.columns([1, 1.5, 1])
        with c_mid:
            with st.container(border=True):
                st.subheader("🔐 Müşteri Katalog Girişi")

                if hatali_sayac >= 5:
                    st.error("🚨 **Çok fazla hatalı giriş denemesi!** Güvenlik nedeniyle bu oturum geçici olarak kilitlendi. Erişim desteği için Haccar Tekstil ile iletişime geçin.")
                    st.stop()

                st.write("Kataloğu görüntülemek için **Şirket Adınızı**, **Telefon Numaranızı** ve **Şifrenizi** girin.")
                st.caption("ℹ️ İlk kez giriş yapıyorsanız bilgilerinizi ve belirlediğiniz şifreyi yazarak erişim onayı talep edebilirsiniz.")

                m_firma = st.text_input("Şirket / Firma Adı *", placeholder="Örn: İpekyol Giyim...", key="kat_giris_firma")
                m_tel = st.text_input("Telefon Numarası *", placeholder="Örn: 0532 123 45 67", key="kat_giris_tel")
                m_sifre = st.text_input("Şifreniz *", type="password", placeholder="Şifrenizi girin...", key="kat_giris_sifre")

                if st.button("📖 Giriş Yap / Erişim Talep Et", type="primary", use_container_width=True, key="btn_katalog_giris"):
                    f_temiz = metin_hucre_temizle(m_firma)
                    t_temiz = metin_hucre_temizle(m_tel)
                    s_temiz = metin_hucre_temizle(m_sifre)

                    if len(f_temiz) < 2 or len(_tel_sadece_rakam(t_temiz)) < 10 or len(s_temiz) < 4:
                        st.error("Lütfen geçerli bir Şirket Adı, 10 haneli Telefon Numarası ve en az 4 karakterli bir Şifre girin.")
                    else:
                        kayit = musteri_kayit_bul(df_musteriler, f_temiz, t_temiz)
                        durum = kayit.get("portal_durum", "").strip() if kayit else ""

                        if durum == "Engelli":
                            katalog_giris_kaydet(kayit["firma_adi"], t_temiz, "⛔ Engelli Hesap Giriş Denemesi")
                            st.error("⛔ Bu hesabın katalog erişimi kısıtlanmıştır. Bilgi almak için Haccar Tekstil ile iletişime geçin.")

                        elif kayit is not None and durum == "Onaylı":
                            if sifre_dogrula(s_temiz, kayit.get("portal_sifre", "")):
                                st.session_state["katalog_hatali_deneme"] = 0
                                katalog_giris_kaydet(kayit["firma_adi"], t_temiz, "✅ Onaylı Müşteri Girişi")
                                st.session_state["musteri_katalog_giris_ok"] = True
                                st.session_state["musteri_katalog_bilgi"] = {
                                    "firma": kayit["firma_adi"],
                                    "telefon": t_temiz,
                                }
                                st.rerun()
                            else:
                                yeni_sayac = hatali_sayac + 1
                                st.session_state["katalog_hatali_deneme"] = yeni_sayac
                                etiket = f"🚨 BLOKE ({yeni_sayac}. Hatalı Şifre)" if yeni_sayac >= 5 else f"⚠️ Hatalı Şifre ({yeni_sayac}/5)"
                                katalog_giris_kaydet(kayit["firma_adi"], t_temiz, etiket)
                                st.error(f"⚠️ Şifreniz hatalı ({yeni_sayac}/5). Şifrenizi unuttuysanız Haccar Tekstil'den sıfırlama talep edebilirsiniz.")

                        elif kayit is not None and durum == "Onay Bekliyor":
                            katalog_giris_kaydet(kayit["firma_adi"], t_temiz, "⏳ Onay Bekleyen Müşteri Denemesi")
                            st.warning(f"⏳ **{kayit['firma_adi']}** için erişim talebiniz alınmış durumda ve **Haccar Tekstil onayı bekliyor**. Onaylandığında aynı şifrenizle giriş yapabilirsiniz.")

                        else:
                            musteri_onay_basvurusu_kaydet(kayit, f_temiz, t_temiz, s_temiz)
                            onbellegi_temizle()
                            etiket_ad = kayit["firma_adi"] if kayit else f_temiz
                            katalog_giris_kaydet(etiket_ad, t_temiz, "🆕 Yeni Erişim Onay Talebi")
                            st.success(f"✅ **{etiket_ad}** için katalog erişim talebiniz oluşturuldu! **Haccar Tekstil** onayladıktan sonra belirlediğiniz şifre ile giriş yapabilirsiniz.")
        st.stop()

    m_bilgi = st.session_state.get("musteri_katalog_bilgi", {})
    firma_adi_aktif = m_bilgi.get("firma", "Değerli Müşterimiz")
    hedef_satici_tel = str(st.secrets.get("WHATSAPP_SIPARIS_NO", "")).strip()

    ust_b1, ust_b2, ust_b3 = st.columns([2.6, 1.4, 0.8])
    with ust_b1:
        st.success(f"👋 Hoş geldiniz, **{firma_adi_aktif}**")
    with ust_b2:
        genel_wa_mesaj = f"Merhaba Haccar Tekstil, {firma_adi_aktif} olarak güncel hazır stok kataloğunuz üzerinden iletişime geçiyorum."
        whatsapp_iletisim_butonu_ciz(genel_wa_mesaj, hedef_satici_tel, "📲 WhatsApp ile İletişime Geç", "ust_genel_wa")
    with ust_b3:
        if st.button("🚪 Çıkış", use_container_width=True, key="btn_musteri_cikis"):
            st.session_state["musteri_katalog_giris_ok"] = False
            st.session_state.pop("musteri_katalog_bilgi", None)
            st.rerun()

    if df_toplar.empty:
        st.info("Şu an katalogda listelenecek hazır stok bulunmuyor.")
        return

    dep = df_toplar[df_toplar["durum"] == "Depoda"].copy()
    if dep.empty:
        st.info("Şu an depoda hazır stok bulunmuyor.")
        return

    dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
    dep["metre_num"] = dep["metre"].apply(sayi_temizle)
    k_map = df_kartela.copy()
    k_map["renk_no"] = k_map["renk_no"].astype(str).str.strip()
    if "gorsel_url" not in k_map.columns:
        k_map["gorsel_url"] = ""

    dep = dep.merge(k_map[["renk_no", "kalite_ad", "renk_adi", "gorsel_url"]], on="renk_no", how="left")
    dep["kalite_ad"] = dep["kalite_ad"].fillna("Diğer Kumaşlar")
    dep["renk_adi"] = dep["renk_adi"].fillna("")
    dep["gorsel_url"] = dep["gorsel_url"].fillna("")

    ozet = (
        dep.groupby(["kalite_ad", "renk_no", "renk_adi", "gorsel_url"], as_index=False)
        .agg(Top=("id", "count"), Metre=("metre_num", "sum"))
        .sort_values(["kalite_ad", "Metre"], ascending=[True, False])
        .reset_index(drop=True)
    )

    fc1, fc2 = st.columns([1.5, 2])
    with fc1:
        sec_kalite = st.selectbox("Kumaş Kalitesi Seçin", ["Tümü"] + sorted(ozet["kalite_ad"].unique().tolist()), key="katalog_musteri_kalite")
    with fc2:
        renk_ara = st.text_input("🔍 Renk Kodu veya Renk Adı Ara", placeholder="Örn: 5321, Siyah, Ekru, Petrol...", key="katalog_musteri_ara")

    filt = ozet.copy()
    if sec_kalite != "Tümü":
        filt = filt[filt["kalite_ad"] == sec_kalite]
    if renk_ara.strip():
        q = tr_kucuk(renk_ara.strip())
        filt = filt[
            filt["renk_no"].apply(lambda x: q in tr_kucuk(x)) |
            filt["renk_adi"].apply(lambda x: q in tr_kucuk(x)) |
            filt["kalite_ad"].apply(lambda x: q in tr_kucuk(x))
        ]

    if filt.empty:
        st.warning("Aramanıza uygun hazır stok bulunamadı.")
        return

    for kalite_adi, grp in filt.groupby("kalite_ad", sort=True):
        st.markdown(f"### 🧵 {kalite_adi}")
        satirlar_list = list(grp.iterrows())
        for i in range(0, len(satirlar_list), 3):
            cols = st.columns(3)
            for j, (_, row) in enumerate(satirlar_list[i:i + 3]):
                with cols[j]:
                    with st.container(border=True):
                        r_no = str(row["renk_no"]).strip()
                        r_ad = str(row["renk_adi"]).strip()
                        g_ref = str(row["gorsel_url"]).strip()
                        mevcut_top = int(row["Top"])
                        mevcut_mt = float(row["Metre"])

                        if g_ref:
                            img_bytes = drive_gorsel_bytes_getir(g_ref)
                            if img_bytes:
                                st.image(img_bytes, use_container_width=True)
                            else:
                                st.markdown("<div style='height:140px;background:#f1f5f9;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#64748b;font-size:13px;'>📷 Kartela Görseli</div>", unsafe_allow_html=True)
                        else:
                            st.markdown("<div style='height:140px;background:#f8fafc;border:1px dashed #cbd5e1;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#94a3b8;font-size:13px;'>Kartela Fotoğrafı Eklenmemiş</div>", unsafe_allow_html=True)

                        baslik_txt = f"**{r_no}** — {r_ad}" if r_ad else f"**Renk No: {r_no}**"
                        st.markdown(baslik_txt)
                        st.write(f"📦 **{mevcut_top} Top**  |  📏 **{mevcut_mt:,.2f} mt**")

                        renk_tam_ad = f"{r_no} ({r_ad})" if r_ad else r_no
                        kart_wa_mesaj = f"Merhaba Haccar Tekstil, {firma_adi_aktif} olarak kataloğunuzdaki *{kalite_adi} — Renk: {renk_tam_ad}* ({mevcut_top} Top / {mevcut_mt:,.2f} mt) hakkında bilgi ve sipariş için yazıyorum."
                        whatsapp_iletisim_butonu_ciz(kart_wa_mesaj, hedef_satici_tel, "💬 Bu Renk İçin İletişime Geç", f"kart_wa_{r_no}_{i}_{j}")
        st.markdown("---")
