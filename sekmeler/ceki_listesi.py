import streamlit as st
import pandas as pd

from config_db import (
    ws_toplar,
    ws_sevkiyat,
    ws_musteriler,
    TOPLAR_KOLONLARI,
    SEVKIYAT_KOLONLARI,
    sevkiyat_baslik_kontrol,
    onbellegi_temizle,
    musteri_secici_bileseni,
    yeni_musteri_sisteme_kaydet,
)
from utils import (
    simdi_damga,
    sayi_temizle,
    tr_sayi_yaz,
    tr_kucuk,
    metin_hucre_temizle,
    barkod_temizle,
    musteri_tam_adres_bul,
)
from pdf_service import (
    pdf_olustur,
    pdf_direkt_ac_butonu_ciz,
    whatsapp_pdf_gonder_butonu_ciz,
    pdf_zarf_olustur,
    zarf_yazdir_butonu_ciz,
)
from email_service import ceki_listesi_otomatik_mail_gonder

_TR_ALFABE = "0123456789abcçdefgğhıijklmnoöprsştuüvyzqwx"
_TR_SIRA_MAP = {ch: idx for idx, ch in enumerate(_TR_ALFABE)}


def _tr_alfabetik_anahtar(metin):
    s = tr_kucuk(str(metin or "").strip())
    return tuple(_TR_SIRA_MAP.get(ch, 100 + ord(ch)) for ch in s)


def _musteri_eposta_bul(df_musteriler, firma_adi):
    if df_musteriler is None or df_musteriler.empty or not firma_adi:
        return ""
    kolon_map = {tr_kucuk(str(c).strip()): c for c in df_musteriler.columns}
    eposta_kol = None
    for aday in ["eposta", "e-posta", "e_posta", "email", "mail"]:
        if aday in kolon_map:
            eposta_kol = kolon_map[aday]
            break
    if not eposta_kol or "firma_adi" not in df_musteriler.columns:
        return ""
    hedef = tr_kucuk(str(firma_adi).strip())
    eslesen = df_musteriler[
        df_musteriler["firma_adi"].fillna("").astype(str).apply(lambda x: tr_kucuk(x.strip()) == hedef)
    ]
    if not eslesen.empty:
        return str(eslesen.iloc[0][eposta_kol]).strip()
    return ""


def _musteri_eposta_kaydet(firma_adi, yeni_eposta, aktif_kullanici):
    try:
        eposta_temiz = str(yeni_eposta or "").strip()
        firma_temiz = str(firma_adi or "").strip()
        if not eposta_temiz or not firma_temiz:
            return False

        tum_degerler = ws_musteriler.get_all_values()
        if not tum_degerler:
            baslik = ["id", "firma_adi", "yetkili", "telefon", "eposta", "adres", "notlar", "ekleyen", "ekleme_tarihi"]
            ws_musteriler.update("A1", [baslik], value_input_option="USER_ENTERED")
            tum_degerler = [baslik]

        baslik = tum_degerler[0]
        kolon_map = {tr_kucuk(str(c).strip()): idx for idx, c in enumerate(baslik)}

        eposta_idx = None
        for aday in ["eposta", "e-posta", "e_posta", "email", "mail"]:
            if aday in kolon_map:
                eposta_idx = kolon_map[aday]
                break

        if eposta_idx is None:
            baslik.append("eposta")
            eposta_idx = len(baslik) - 1
            ws_musteriler.update_cell(1, eposta_idx + 1, "eposta")

        firma_idx = kolon_map.get("firma_adi", 1)
        hedef_norm = tr_kucuk(firma_temiz)

        for satir_no, satir in enumerate(tum_degerler[1:], start=2):
            mevcut_firma = str(satir[firma_idx]).strip() if len(satir) > firma_idx else ""
            if tr_kucuk(mevcut_firma) == hedef_norm:
                ws_musteriler.update_cell(satir_no, eposta_idx + 1, eposta_temiz)
                return True

        # Firma tabloda hiç yoksa yeni satır olarak ekle
        son_id = 0
        for r in tum_degerler[1:]:
            if r and str(r[0]).strip().isdigit():
                son_id = max(son_id, int(str(r[0]).strip()))

        yeni_satir = [""] * len(baslik)
        if "id" in kolon_map:
            yeni_satir[kolon_map["id"]] = str(son_id + 1)
        if firma_idx < len(yeni_satir):
            yeni_satir[firma_idx] = firma_temiz
        yeni_satir[eposta_idx] = eposta_temiz
        if "ekleyen" in kolon_map:
            yeni_satir[kolon_map["ekleyen"]] = str(aktif_kullanici).strip()
        if "ekleme_tarihi" in kolon_map:
            yeni_satir[kolon_map["ekleme_tarihi"]] = simdi_damga()

        ws_musteriler.append_row(yeni_satir, value_input_option="USER_ENTERED")
        return True
    except Exception:
        return False


def ceki_listesi_iptal_ve_stoga_iade(hedef_fis_no, aktif_kullanici):
    tum_svk = ws_sevkiyat.get_all_values()
    if len(tum_svk) <= 1:
        return 0
    svk_baslik = tum_svk[0]
    fis_idx = svk_baslik.index("fis_no") if "fis_no" in svk_baslik else 1
    renk_idx = svk_baslik.index("renk_no") if "renk_no" in svk_baslik else 4
    mt_idx = svk_baslik.index("metre") if "metre" in svk_baslik else 5
    kg_idx = svk_baslik.index("kg") if "kg" in svk_baslik else 6
    top_id_idx = svk_baslik.index("top_id") if "top_id" in svk_baslik else -1

    silinecek, kalan = [], [svk_baslik]
    for row in tum_svk[1:]:
        if len(row) > fis_idx and str(row[fis_idx]).strip() == str(hedef_fis_no).strip():
            silinecek.append(row)
        else:
            kalan.append(row)
    if not silinecek:
        return 0

    tum_toplar = ws_toplar.get_all_values()
    iade_say = 0
    if len(tum_toplar) > 1:
        top_baslik = tum_toplar[0]
        for k in TOPLAR_KOLONLARI:
            if k not in top_baslik:
                top_baslik.append(k)
        top_satirlar = [r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)] for r in tum_toplar[1:]]
        for svk_r in silinecek:
            tid = str(svk_r[top_id_idx]).strip() if (top_id_idx != -1 and len(svk_r) > top_id_idx) else ""
            s_renk = str(svk_r[renk_idx]).strip() if len(svk_r) > renk_idx else ""
            s_mt = sayi_temizle(svk_r[mt_idx]) if len(svk_r) > mt_idx else 0.0
            s_kg = sayi_temizle(svk_r[kg_idx]) if len(svk_r) > kg_idx else 0.0
            eslesti = False
            if tid:
                for t_r in top_satirlar:
                    if str(t_r[0]).strip() == tid:
                        if str(t_r[6]).strip() == "Depoda":
                            t_r[4] = tr_sayi_yaz(sayi_temizle(t_r[4]) + s_mt)
                            t_r[5] = tr_sayi_yaz(sayi_temizle(t_r[5]) + s_kg)
                        else:
                            t_r[6] = "Depoda"
                        eslesti = True
                        iade_say += 1
                        break
            if not eslesti:
                for t_r in top_satirlar:
                    if str(t_r[6]).strip() == "Sevk Edildi" and str(t_r[1]).strip() == s_renk and abs(sayi_temizle(t_r[4]) - s_mt) < 0.02:
                        t_r[6] = "Depoda"
                        eslesti = True
                        iade_say += 1
                        break
            if not eslesti and s_mt > 0:
                idler = [int(r[0]) for r in top_satirlar if str(r[0]).strip().isdigit()]
                y_id = (max(idler) + 1) if idler else 1
                yeni_s = [str(y_id), s_renk, "İade / İptal", "-", tr_sayi_yaz(s_mt), tr_sayi_yaz(s_kg), "Depoda", "", aktif_kullanici, simdi_damga(), "", ""]
                yeni_s = yeni_s[:len(top_baslik)] + [""] * max(0, len(top_baslik) - len(yeni_s))
                top_satirlar.append(yeni_s)
                iade_say += 1
        ws_toplar.clear()
        ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")

    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", kalan, value_input_option="USER_ENTERED")
    return iade_say


def ceki_listesi_guncelle(eski_fis_no, yeni_fis_no, yeni_firma, yeni_tarih, guncel_satirlar_df, eklenecek_yeni_top_idler, aktif_kullanici):
    sevkiyat_baslik_kontrol()
    tum_svk = ws_sevkiyat.get_all_values()
    svk_baslik = tum_svk[0] if tum_svk else SEVKIYAT_KOLONLARI.copy()
    for k in SEVKIYAT_KOLONLARI:
        if k not in svk_baslik:
            svk_baslik.append(k)

    fis_idx = svk_baslik.index("fis_no")
    renk_idx = svk_baslik.index("renk_no")
    mt_idx = svk_baslik.index("metre")
    kg_idx = svk_baslik.index("kg")
    top_id_idx = svk_baslik.index("top_id")
    sevk_eden_idx = svk_baslik.index("sevk_eden")

    eski_svk, diger_svk, max_svk_id = {}, [], 0

    for r in tum_svk[1:]:
        r_tam = r + [""] * (len(svk_baslik) - len(r))
        if str(r_tam[0]).strip().isdigit():
            max_svk_id = max(max_svk_id, int(str(r_tam[0]).strip()))
        if str(r_tam[fis_idx]).strip() == str(eski_fis_no).strip():
            eski_svk[str(r_tam[0]).strip()] = r_tam
        else:
            diger_svk.append(r_tam)

    tum_toplar = ws_toplar.get_all_values()
    top_baslik = tum_toplar[0]
    top_satirlar = [r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)] for r in tum_toplar[1:]]

    korunan, yeni_bu_fis = set(), []
    guncel_zaman = simdi_damga()
    for _, row in guncel_satirlar_df.iterrows():
        sid = str(row["svk_id"]).strip()
        r_val = str(row["Renk No"]).strip()
        m_val = sayi_temizle(row["Metre (mt)"])
        k_val = sayi_temizle(row["Kilo (kg)"])
        tid = str(row.get("top_id", "")).strip()
        if m_val <= 0:
            continue
        korunan.add(sid)
        onceki_sevk_eden = eski_svk[sid][sevk_eden_idx] if sid in eski_svk and eski_svk[sid][sevk_eden_idx] else aktif_kullanici
        if aktif_kullanici not in onceki_sevk_eden:
            onceki_sevk_eden = f"{onceki_sevk_eden} (Düz: {aktif_kullanici})"
        yeni_bu_fis.append([sid, yeni_fis_no.strip(), yeni_tarih.strip(), yeni_firma.strip(), r_val, tr_sayi_yaz(m_val), tr_sayi_yaz(k_val), tid, onceki_sevk_eden, guncel_zaman])
        if tid:
            for t_r in top_satirlar:
                if str(t_r[0]).strip() == tid and str(t_r[6]).strip() == "Sevk Edildi":
                    t_r[1], t_r[4], t_r[5] = r_val, tr_sayi_yaz(m_val), tr_sayi_yaz(k_val)
                    break

    iade_say = 0
    for eid, er in eski_svk.items():
        if eid not in korunan:
            tid, sr, sm, sk = str(er[top_id_idx]).strip(), str(er[renk_idx]).strip(), sayi_temizle(er[mt_idx]), sayi_temizle(er[kg_idx])
            eslesti = False
            if tid:
                for t_r in top_satirlar:
                    if str(t_r[0]).strip() == tid:
                        if str(t_r[6]).strip() == "Depoda":
                            t_r[4], t_r[5] = tr_sayi_yaz(sayi_temizle(t_r[4]) + sm), tr_sayi_yaz(sayi_temizle(t_r[5]) + sk)
                        else:
                            t_r[6] = "Depoda"
                        eslesti, iade_say = True, iade_say + 1
                        break
            if not eslesti:
                for t_r in top_satirlar:
                    if str(t_r[6]).strip() == "Sevk Edildi" and str(t_r[1]).strip() == sr and abs(sayi_temizle(t_r[4]) - sm) < 0.02:
                        t_r[6], iade_say = "Depoda", iade_say + 1
                        break

    eklenen_say = 0
    if eklenecek_yeni_top_idler:
        h_set = {str(x).strip() for x in eklenecek_yeni_top_idler}
        for t_r in top_satirlar:
            tid_s = str(t_r[0]).strip()
            if tid_s in h_set and str(t_r[6]).strip() == "Depoda":
                t_r[6] = "Sevk Edildi"
                max_svk_id += 1
                eklenen_say += 1
                yeni_bu_fis.append([str(max_svk_id), yeni_fis_no.strip(), yeni_tarih.strip(), yeni_firma.strip(), str(t_r[1]).strip(), tr_sayi_yaz(sayi_temizle(t_r[4])), tr_sayi_yaz(sayi_temizle(t_r[5])), tid_s, aktif_kullanici, guncel_zaman])

    ws_toplar.clear()
    ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")
    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", [svk_baslik] + diger_svk + yeni_bu_fis, value_input_option="USER_ENTERED")
    return iade_say, eklenen_say


def render_ceki_listesi(df_kartela, df_toplar, df_sevkiyat, df_musteriler, aktif_kullanici):
    st.subheader("📄 Müşteri Çeki Listeleri")

    if "mail_sonucu" in st.session_state:
        durum_tip, durum_metin = st.session_state["mail_sonucu"]
        if durum_tip == "success":
            st.success(durum_metin)
        else:
            st.error(durum_metin)
        del st.session_state["mail_sonucu"]

    if df_sevkiyat.empty:
        st.info("Henüz kesilmiş sevkiyat fişi yok.")
        return

    svk_tam = df_sevkiyat.copy()
    svk_tam["renk_no"] = svk_tam["renk_no"].astype(str)
    svk_tam["metre_num"] = svk_tam["metre"].apply(sayi_temizle)
    svk_tam["kg_num"] = svk_tam["kg"].apply(sayi_temizle)
    svk_tam["sevk_eden"] = svk_tam["sevk_eden"].fillna("").astype(str) if "sevk_eden" in svk_tam.columns else ""
    zaman_kolonu = "tarih_saat" if "tarih_saat" in svk_tam.columns else ("islem_zamani" if "islem_zamani" in svk_tam.columns else "")
    svk_tam["islem_zamani"] = svk_tam[zaman_kolonu].fillna("").astype(str) if zaman_kolonu else ""
    svk_tam["top_id_str"] = svk_tam["top_id"].fillna("").astype(str).str.strip() if "top_id" in svk_tam.columns else ""

    top_barkod_map = {}
    if not df_toplar.empty and "id" in df_toplar.columns and "barkod" in df_toplar.columns:
        for _, tr in df_toplar.iterrows():
            tid_k = metin_hucre_temizle(tr.get("id", ""))
            if tid_k:
                top_barkod_map[tid_k] = barkod_temizle(tr.get("barkod", ""))
    svk_tam["barkod_str"] = svk_tam["top_id_str"].map(top_barkod_map).fillna("")

    k_map = df_kartela.copy()
    k_map["renk_no"] = k_map["renk_no"].astype(str)
    svk_tam = svk_tam.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    svk_tam["kalite_ad"] = svk_tam["kalite_ad"].fillna("-")
    svk_tam["renk_adi"] = svk_tam["renk_adi"].fillna("")

    ozet_liste = []
    for fis_no_grp, grp in svk_tam.groupby("fis_no", sort=False):
        tarih_str = str(grp["tarih"].iloc[0])
        tarih_dt = pd.to_datetime(tarih_str, format="%d.%m.%Y", errors="coerce")
        yapanlar = sorted({x.strip() for x in grp["sevk_eden"].tolist() if x.strip()}, key=_tr_alfabetik_anahtar)
        zamanlar = [x.strip() for x in grp["islem_zamani"].tolist() if x.strip()]
        ozet_liste.append({
            "Tarih": tarih_dt if pd.notna(tarih_dt) else pd.NaT,
            "Tarih_Metin": tarih_str,
            "Fiş No": str(fis_no_grp),
            "Müşteri / Firma": str(grp["firma"].iloc[0]).strip(),
            "Kumaşlar": ", ".join(sorted(grp["kalite_ad"].unique().tolist(), key=_tr_alfabetik_anahtar)),
            "Renkler": ", ".join(sorted(grp["renk_no"].unique().tolist(), key=_tr_alfabetik_anahtar)),
            "Top": len(grp),
            "Metre (mt)": round(float(grp["metre_num"].sum()), 2),
            "Kilo (kg)": round(float(grp["kg_num"].sum()), 2),
            "Sevk Eden": ", ".join(yapanlar) if yapanlar else "-",
            "İşlem Zamanı": zamanlar[-1] if zamanlar else tarih_str,
        })

    fis_ozet_df = pd.DataFrame(ozet_liste).iloc[::-1].reset_index(drop=True)

    cf1, cf2 = st.columns([1.4, 1.0])
    with cf1:
        arama_metni = st.text_input(
            "🔍 Çeki Listesi Ara",
            placeholder="Müşteri, kumaş, renk, fiş no veya personel...",
            key="ceki_arama",
        )
    with cf2:
        musteri_secenekleri = ["Tümü"] + sorted(
            [m for m in fis_ozet_df["Müşteri / Firma"].unique().tolist() if m],
            key=_tr_alfabetik_anahtar,
        )
        secili_ceki_musteri = st.selectbox("Müşteri Filtrele", musteri_secenekleri, key="ceki_musteri_filtre")

    gosterilen_fisler = fis_ozet_df.copy()

    if secili_ceki_musteri != "Tümü":
        gosterilen_fisler = gosterilen_fisler[gosterilen_fisler["Müşteri / Firma"] == secili_ceki_musteri]

    if arama_metni.strip():
        q = tr_kucuk(arama_metni.strip())
        maske_arama = (
            gosterilen_fisler["Müşteri / Firma"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_fisler["Kumaşlar"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_fisler["Renkler"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_fisler["Fiş No"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_fisler["Sevk Eden"].apply(lambda x: q in tr_kucuk(x))
        )
        gosterilen_fisler = gosterilen_fisler[maske_arama]

    gosterilen_fisler = gosterilen_fisler.reset_index(drop=True)

    if gosterilen_fisler.empty:
        st.warning("Filtre veya aramanızla eşleşen çeki listesi bulunamadı.")
        return

    cm1, cm2, cm3, cm4 = st.columns(4)
    cm1.metric("Listelenen Fiş", f"{len(gosterilen_fisler)} Fiş")
    cm2.metric("Toplam Top", f"{int(gosterilen_fisler['Top'].sum())} Top")
    cm3.metric("Toplam Metre", f"{float(gosterilen_fisler['Metre (mt)'].sum()):.2f} mt")
    cm4.metric("Toplam Kilo", f"{float(gosterilen_fisler['Kilo (kg)'].sum()):.2f} kg")

    st.caption("↕️ Sıralamak için tablo sütun başlıklarına dokunun. Detay görmek için bir satıra dokunun.")

    secim_olayi = st.dataframe(
        gosterilen_fisler[["Tarih", "Fiş No", "Müşteri / Firma", "Kumaşlar", "Top", "Metre (mt)", "Sevk Eden"]],
        use_container_width=True,
        hide_index=True,
        height=560,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "Tarih": st.column_config.DateColumn("Tarih", format="DD.MM.YYYY", width="small"),
            "Fiş No": st.column_config.TextColumn("Fiş No", width="small"),
            "Müşteri / Firma": st.column_config.TextColumn("Müşteri / Firma", width="medium"),
            "Kumaşlar": st.column_config.TextColumn("Kumaşlar", width="large"),
            "Top": st.column_config.NumberColumn("Top", format="%d", width="small"),
            "Metre (mt)": st.column_config.NumberColumn("Metre (mt)", format="%.2f", width="small"),
            "Sevk Eden": st.column_config.TextColumn("Sevk Eden", width="small"),
        },
        key=f"ceki_tablosu_secim_{secili_ceki_musteri}"
    )

    secili_indeksler = secim_olayi.selection.rows if secim_olayi and secim_olayi.selection else []
    if not secili_indeksler or secili_indeksler[0] >= len(gosterilen_fisler):
        return

    secili_idx = secili_indeksler[0]
    secili_fis_satiri = gosterilen_fisler.iloc[secili_idx]
    sec_fis_no = secili_fis_satiri["Fiş No"]
    firma_adi_secili = secili_fis_satiri["Müşteri / Firma"]
    tarih_secili = secili_fis_satiri["Tarih_Metin"]
    sevk_eden_secili = secili_fis_satiri["Sevk Eden"]
    zaman_secili = secili_fis_satiri["İşlem Zamanı"]
    musteri_adres_secili, musteri_tel_secili = musteri_tam_adres_bul(df_musteriler, firma_adi_secili)
    musteri_eposta_secili = _musteri_eposta_bul(df_musteriler, firma_adi_secili)

    st.markdown("---")
    st.markdown(f"#### 📋 Fiş #{sec_fis_no} — **{firma_adi_secili}** ({tarih_secili})")
    st.caption(f"👤 **Sevk Eden:** {sevk_eden_secili}  |  🕒 **İşlem Zamanı:** {zaman_secili}")

    y_col1, y_col2 = st.columns(2)
    with y_col1:
        if st.button("✏️ Düzenle", use_container_width=True, key="btn_duzenle_tetik"):
            if st.session_state.get("duzenleme_modu_fis") == sec_fis_no:
                del st.session_state["duzenleme_modu_fis"]
            else:
                st.session_state["duzenleme_modu_fis"] = sec_fis_no
                st.session_state.pop("iptal_onay_fis", None)
    with y_col2:
        if st.button("🗑️ Sil / İptal", use_container_width=True, key="btn_iptal_tetik"):
            st.session_state["iptal_onay_fis"] = sec_fis_no
            st.session_state.pop("duzenleme_modu_fis", None)

    if st.session_state.get("iptal_onay_fis") == sec_fis_no:
        st.warning(f"⚠️ **{sec_fis_no}** numaralı çeki listesini iptal ettiğinizde içindeki toplar stoğa ('Depoda') geri eklenecektir.")
        oc1, oc2 = st.columns(2)
        with oc1:
            if st.button("✅ Evet, İptal Et", type="primary", use_container_width=True, key="btn_iptal_onayla"):
                iade_adedi = ceki_listesi_iptal_ve_stoga_iade(sec_fis_no, aktif_kullanici)
                onbellegi_temizle()
                del st.session_state["iptal_onay_fis"]
                st.session_state["basari_mesaji"] = f"♻️ Fiş No **{sec_fis_no}** ({aktif_kullanici} tarafından) iptal edildi ve **{iade_adedi} top** stoğa geri eklendi!"
                st.rerun()
        with oc2:
            if st.button("❌ Vazgeç", use_container_width=True, key="btn_iptal_vazgec"):
                del st.session_state["iptal_onay_fis"]
                st.rerun()

    detay = svk_tam[svk_tam["fis_no"] == sec_fis_no].copy()

    if st.session_state.get("duzenleme_modu_fis") == sec_fis_no:
        with st.container(border=True):
            st.markdown("#### ✏️ Çeki Listesi Düzenleme")
            dc1, dc2, dc3 = st.columns([2, 1, 1])
            with dc1:
                duz_firma, duz_yeni_mi, duz_yeni_detay = musteri_secici_bileseni(df_musteriler, df_sevkiyat, f"duz_{sec_fis_no}", "Müşteri / Firma", firma_adi_secili)
            with dc2:
                duz_fis_no = st.text_input("Fiş No", value=sec_fis_no, key=f"duz_fis_no_{sec_fis_no}")
            with dc3:
                duz_tarih = st.text_input("Tarih", value=tarih_secili, key=f"duz_tarih_{sec_fis_no}")

            duz_tablo_ham = pd.DataFrame({
                "svk_id": detay["id"].values,
                "top_id": detay["top_id"].values if "top_id" in detay.columns else [""] * len(detay),
                "Barkod": detay["barkod_str"].values,
                "Kalite Adı": detay["kalite_ad"].values,
                "Renk No": detay["renk_no"].values,
                "Metre (mt)": detay["metre_num"].values,
                "Kilo (kg)": detay["kg_num"].values,
            })
            duzenlenen_kalemler = st.data_editor(
                duz_tablo_ham, num_rows="dynamic", use_container_width=True, hide_index=True,
                disabled=["svk_id", "top_id", "Barkod", "Kalite Adı"],
                column_config={
                    "Renk No": st.column_config.SelectboxColumn("Renk No", options=sorted(k_map["renk_no"].tolist(), key=_tr_alfabetik_anahtar) if not k_map.empty else None),
                    "Metre (mt)": st.column_config.NumberColumn("Metre (mt)", min_value=0.1, step=0.1, format="%.2f"),
                    "Kilo (kg)": st.column_config.NumberColumn("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f"),
                },
                key=f"ceki_duzenle_editor_{sec_fis_no}"
            )

            eklenecek_top_idler = []
            depodaki_bos_toplar = df_toplar[df_toplar["durum"] == "Depoda"].copy() if not df_toplar.empty else pd.DataFrame()
            if not depodaki_bos_toplar.empty:
                depodaki_bos_toplar["renk_no"] = depodaki_bos_toplar["renk_no"].astype(str)
                depodaki_bos_toplar = depodaki_bos_toplar.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
                depodaki_bos_toplar["kalite_ad"] = depodaki_bos_toplar["kalite_ad"].fillna("Tanımsız")
                depodaki_bos_toplar = depodaki_bos_toplar.sort_values(
                    by=["kalite_ad", "renk_no"],
                    key=lambda s: s.map(_tr_alfabetik_anahtar),
                )
                depodaki_bos_toplar["etiket"] = "Top #" + depodaki_bos_toplar["id"].astype(str) + " | " + depodaki_bos_toplar["kalite_ad"] + " (" + depodaki_bos_toplar["renk_no"] + ") - " + depodaki_bos_toplar["metre"].astype(str) + " mt"
                secilen_ek = st.multiselect("➕ Depodan Yeni Top Ekle (Opsiyonel)", options=depodaki_bos_toplar["etiket"].tolist(), key=f"ceki_ek_top_{sec_fis_no}")
                eklenecek_top_idler = [e.split(" | ")[0].replace("Top #", "").strip() for e in secilen_ek]

            kb1, kb2 = st.columns(2)
            with kb1:
                if st.button("💾 Kaydet", type="primary", use_container_width=True, key=f"btn_duz_kaydet_{sec_fis_no}"):
                    if not duz_firma or not duz_fis_no.strip():
                        st.error("Müşteri adı ve Fiş No boş bırakılamaz.")
                    else:
                        yeni_mus_not = ""
                        if duz_firma and yeni_musteri_sisteme_kaydet(df_musteriler, duz_firma, duz_yeni_detay, aktif_kullanici):
                            yeni_mus_not = f" (🆕 '{duz_firma}' yeni müşteri olarak sisteme eklendi!)"
                        iade_ed, eklenen = ceki_listesi_guncelle(sec_fis_no, duz_fis_no, duz_firma, duz_tarih, duzenlenen_kalemler, eklenecek_top_idler, aktif_kullanici)
                        onbellegi_temizle()
                        del st.session_state["duzenleme_modu_fis"]
                        st.session_state["basari_mesaji"] = f"✅ Çeki listesi (**{duz_fis_no.strip()}**) **{aktif_kullanici}** tarafından güncellendi!{yeni_mus_not}"
                        st.rerun()
            with kb2:
                if st.button("❌ İptal", use_container_width=True, key=f"btn_duz_iptal_{sec_fis_no}"):
                    del st.session_state["duzenleme_modu_fis"]
                    st.rerun()

    detay_sirali = detay.sort_values(
        by=["kalite_ad", "renk_no"],
        key=lambda s: s.map(_tr_alfabetik_anahtar),
    ).reset_index(drop=True)

    ceki_df = pd.DataFrame({
        "Barkod": detay_sirali["barkod_str"].replace("", "-"),
        "Kalite Adı": detay_sirali["kalite_ad"],
        "Renk No": detay_sirali["renk_no"],
        "Renk Adı": detay_sirali["renk_adi"],
        "Metre (mt)": detay_sirali["metre_num"],
        "Kilo (kg)": detay_sirali["kg_num"]
    })
    st.dataframe(ceki_df, use_container_width=True, hide_index=True, height=420)

    st.markdown("#### Kumaş Toplamı")
    ozet_grup = ceki_df.groupby("Kalite Adı", as_index=False).agg(Top=("Metre (mt)", "count"), Toplam_Mt=("Metre (mt)", "sum"), Toplam_Kg=("Kilo (kg)", "sum"))
    for _, g in ozet_grup.iterrows():
        st.write(f"• **{g['Kalite Adı']}:** {int(g['Top'])} Top | **{float(g['Toplam_Mt']):.2f} mt** | {float(g['Toplam_Kg']):.2f} kg")

    kagit_secimi = st.radio("PDF Sayfa Boyutu", ["A5", "A4 (Yedek)"], horizontal=True, key="pdf_kagit_boyutu")
    secili_format = "A4" if kagit_secimi.startswith("A4") else "A5"

    pdf_bytes = pdf_olustur(ceki_df, sec_fis_no, firma_adi_secili, tarih_secili, format_tipi=secili_format)
    guvenli_firma = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma_adi_secili]).strip()
    dosya_adi_pdf = f"Ceki_Listesi_{sec_fis_no}_{guvenli_firma}.pdf"

    st.markdown("#### Çeki Listesi İşlemleri")
    r1c1, r1c2 = st.columns(2)
    with r1c1:
        pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi_pdf, f"prev_{sec_fis_no}_{secili_format}")
    with r1c2:
        if st.button("📧 Müşteriye Mail At", use_container_width=True, key=f"btn_musteri_mail_{sec_fis_no}"):
            if musteri_eposta_secili and "@" in musteri_eposta_secili:
                with st.spinner(f"Çeki listesi {musteri_eposta_secili} adresine gönderiliyor..."):
                    mail_ok, mail_mesaj = ceki_listesi_otomatik_mail_gonder(
                        musteri_eposta=musteri_eposta_secili,
                        firma_adi=firma_adi_secili,
                        fis_no=sec_fis_no,
                        tarih=tarih_secili,
                        top_sayisi=len(ceki_df),
                        toplam_mt=float(ceki_df["Metre (mt)"].sum()),
                        toplam_kg=float(ceki_df["Kilo (kg)"].sum()),
                        pdf_bytes=pdf_bytes,
                        dosya_adi=dosya_adi_pdf,
                        sadece_musteri=True,
                    )
                st.session_state["mail_sonucu"] = ("success" if mail_ok else "error", f"{'✅' if mail_ok else '⚠️'} {mail_mesaj}")
                st.rerun()
            else:
                st.session_state[f"mail_manuel_sor_{sec_fis_no}"] = True

    if st.session_state.get(f"mail_manuel_sor_{sec_fis_no}"):
        with st.container(border=True):
            st.warning(f"⚠️ **{firma_adi_secili}** kartında kayıtlı e-posta adresi bulunamadı. Göndermek için adresi aşağıya yazın (otomatik müşteri kartına kaydedilir):")
            mc1, mc2 = st.columns([2.2, 1])
            with mc1:
                manuel_alici_mail = st.text_input("Müşteri E-posta Adresi", placeholder="ornek@firma.com", key=f"manuel_mail_in_{sec_fis_no}")
            with mc2:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("📤 Gönder", type="primary", use_container_width=True, key=f"btn_manuel_mail_gonder_{sec_fis_no}"):
                    girilen_mail = manuel_alici_mail.strip()
                    if not girilen_mail or "@" not in girilen_mail:
                        st.error("Lütfen geçerli bir e-posta adresi girin.")
                    else:
                        with st.spinner(f"Çeki listesi {girilen_mail} adresine gönderiliyor ve müşteri kartına kaydediliyor..."):
                            kayit_ok = _musteri_eposta_kaydet(firma_adi_secili, girilen_mail, aktif_kullanici)
                            if kayit_ok:
                                onbellegi_temizle()
                            mail_ok, mail_mesaj = ceki_listesi_otomatik_mail_gonder(
                                musteri_eposta=girilen_mail,
                                firma_adi=firma_adi_secili,
                                fis_no=sec_fis_no,
                                tarih=tarih_secili,
                                top_sayisi=len(ceki_df),
                                toplam_mt=float(ceki_df["Metre (mt)"].sum()),
                                toplam_kg=float(ceki_df["Kilo (kg)"].sum()),
                                pdf_bytes=pdf_bytes,
                                dosya_adi=dosya_adi_pdf,
                                sadece_musteri=True,
                            )
                        kayit_notu = " (💾 E-posta müşteri kartına kaydedildi)" if kayit_ok else ""
                        st.session_state["mail_sonucu"] = (
                            "success" if mail_ok else "error",
                            f"{'✅' if mail_ok else '⚠️'} {mail_mesaj}{kayit_notu}"
                        )
                        st.session_state.pop(f"mail_manuel_sor_{sec_fis_no}", None)
                        st.rerun()

    r2c1, r2c2 = st.columns(2)
    with r2c1:
        st.download_button("📥 PDF İndir", pdf_bytes, dosya_adi_pdf, "application/pdf", type="primary", use_container_width=True, key="btn_indir")
    with r2c2:
        whatsapp_pdf_gonder_butonu_ciz(pdf_bytes, dosya_adi_pdf, firma_adi_secili, musteri_tel_secili, "📲 WhatsApp", f"ceki_{sec_fis_no}_{secili_format}")

    st.markdown("#### ✉️ Nakliyeci / Ambar Zarfı")
    zc_in1, zc_in2 = st.columns([1.2, 1])
    with zc_in1:
        ceki_ambar_adi = st.text_input("Ambar / Nakliyeci Adı (Zorunlu) *", placeholder="Örn: Bursa Anadolu Ambarı...", key=f"ceki_ambar_{sec_fis_no}")
    with zc_in2:
        ceki_zarf_aciklama = st.text_input("📝 Zarf Açıklaması (İsteğe bağlı)", placeholder="Örn: Şube teslim, İrsaliye içindedir...", key=f"ceki_zarf_aciklama_{sec_fis_no}")

    ceki_zarf_adres = st.text_area("Zarf Alıcı Adresi (Sağ Orta)", value=musteri_adres_secili, height=68, placeholder="Müşteri açık adresi...", key=f"ceki_zarf_adres_{sec_fis_no}")
    ceki_zarf_tel_ekle = st.checkbox("📞 Zarf üzerine telefon numarasını ekle", value=False, key=f"ceki_zarf_tel_ekle_{sec_fis_no}")

    if not ceki_ambar_adi.strip():
        st.warning("⚠️ Zarf yazdırmak için **Ambar / Nakliyeci Adı** alanını doldurmanız zorunludur.")
        st.button("✉️ Zarf Yazdır (Ambar Adı Girin)", disabled=True, use_container_width=True, key=f"btn_ceki_zarf_pasif_{sec_fis_no}")
    else:
        try:
            zarf_pdf_ceki = pdf_zarf_olustur(
                ceki_ambar_adi.strip(),
                firma_adi_secili,
                ceki_zarf_adres,
                musteri_tel_secili,
                int(len(ceki_df)),
                telefon_ekle=ceki_zarf_tel_ekle,
                aciklama_metni=ceki_zarf_aciklama.strip(),
            )
        except TypeError:
            zarf_pdf_ceki = pdf_zarf_olustur(
                ceki_ambar_adi.strip(),
                firma_adi_secili,
                ceki_zarf_adres,
                musteri_tel_secili,
                int(len(ceki_df)),
                telefon_ekle=ceki_zarf_tel_ekle,
            )
        zarf_dosya_ceki = f"Zarf_{sec_fis_no}_{guvenli_firma}.pdf"
        zarf_yazdir_butonu_ciz(zarf_pdf_ceki, zarf_dosya_ceki, "✉️ Zarf Yazdır", f"ceki_zarf_{sec_fis_no}")

    if musteri_tel_secili or musteri_eposta_secili:
        bilgi_parcalari = []
        if musteri_tel_secili:
            bilgi_parcalari.append(f"📞 Tel / WhatsApp: **{musteri_tel_secili}**")
        if musteri_eposta_secili:
            bilgi_parcalari.append(f"📧 E-posta: **{musteri_eposta_secili}**")
        st.caption("  |  ".join(bilgi_parcalari))
