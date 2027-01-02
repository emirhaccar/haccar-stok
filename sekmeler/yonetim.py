import streamlit as st
import pandas as pd
import urllib.parse

from config_db import (
    ws_kartela,
    ws_eslestirme,
    ws_toplar,
    ws_sevkiyat,
    ws_musteriler,
    ws_kullanicilar,
    ws_katalog_giris,
    KARTELA_KOLONLARI,
    ESLESTIRME_KOLONLARI,
    MUSTERI_KOLONLARI,
    KULLANICI_KOLONLARI,
    KATALOG_GIRIS_KOLONLARI,
    kolonlari_tamamla,
    kartela_gorseli_drive_yukle,
    kalite_kartela_gorseli_guncelle,
    drive_gorsel_bytes_getir,
    onbellegi_temizle,
)
from utils import (
    sayi_temizle,
    tr_kucuk,
    metin_hucre_temizle,
    musteri_excel_ayristir,
)
from foto_yukleyici import mobil_foto_al

_TR_ALFABE = "0123456789abcçdefgğhıijklmnoöprsştuüvyzqwx"
_TR_SIRA_MAP = {ch: idx for idx, ch in enumerate(_TR_ALFABE)}


def _tr_alfabetik_anahtar(metin):
    s = tr_kucuk(str(metin or "").strip())
    return tuple(_TR_SIRA_MAP.get(ch, 100 + ord(ch)) for ch in s)


def _renk_hareket_sayilari_getir(renk_no_listesi):
    hedefler = {str(r).strip() for r in renk_no_listesi if str(r).strip()}
    sonuc = {r: {"toplar": 0, "eslestirme": 0, "sevkiyat": 0, "toplam": 0} for r in hedefler}
    if not hedefler:
        return sonuc

    hedef_sayfalar = [
        ("toplar", ws_toplar),
        ("eslestirme", ws_eslestirme),
        ("sevkiyat", ws_sevkiyat),
    ]
    for anahtar, ws in hedef_sayfalar:
        try:
            tum_satirlar = ws.get_all_values()
            if len(tum_satirlar) <= 1:
                continue
            basliklar = [str(h).strip() for h in tum_satirlar[0]]
            if "renk_no" not in basliklar:
                continue
            r_idx = basliklar.index("renk_no")
            for i in range(1, len(tum_satirlar)):
                satir = tum_satirlar[i]
                if len(satir) <= r_idx:
                    continue
                val = str(satir[r_idx]).strip()
                if val in sonuc:
                    sonuc[val][anahtar] += 1
                    sonuc[val]["toplam"] += 1
        except Exception:
            pass
    return sonuc


def _bagli_tablolarda_renk_no_guncelle(degisim_haritasi, hedef_kalite_adi=""):
    if not degisim_haritasi:
        return {}

    ozet = {"toplar": 0, "eslestirme": 0, "sevkiyat": 0}
    hedef_sayfalar = [
        ("toplar", ws_toplar),
        ("eslestirme", ws_eslestirme),
        ("sevkiyat", ws_sevkiyat),
    ]

    for anahtar, ws in hedef_sayfalar:
        try:
            tum_satirlar = ws.get_all_values()
            if len(tum_satirlar) <= 1:
                continue
            basliklar = [str(h).strip() for h in tum_satirlar[0]]
            if "renk_no" not in basliklar:
                continue
            r_idx = basliklar.index("renk_no")
            k_idx = basliklar.index("kalite") if "kalite" in basliklar else (basliklar.index("kalite_ad") if "kalite_ad" in basliklar else -1)

            degisti = False
            sayac = 0
            for i in range(1, len(tum_satirlar)):
                satir = tum_satirlar[i]
                if len(satir) <= r_idx:
                    continue
                mevcut_val = str(satir[r_idx]).strip()
                if mevcut_val in degisim_haritasi:
                    satir[r_idx] = degisim_haritasi[mevcut_val]
                    if hedef_kalite_adi and k_idx >= 0 and len(satir) > k_idx:
                        satir[k_idx] = hedef_kalite_adi
                    degisti = True
                    sayac += 1

            if degisti:
                ws.update("A1", tum_satirlar, value_input_option="USER_ENTERED")
                ozet[anahtar] = sayac
        except Exception:
            pass

    return ozet


def _kartela_sheets_yaz(df_kaynak, renk_no_degisimleri=None, hedef_kalite_adi=""):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    temiz_df = df_kaynak.copy()
    for col in KARTELA_KOLONLARI:
        if col not in temiz_df.columns:
            temiz_df[col] = ""
        temiz_df[col] = temiz_df[col].fillna("").astype(str).str.strip()

    temiz_df = temiz_df[(temiz_df["renk_no"] != "") & (temiz_df["kalite_ad"] != "")].reset_index(drop=True)

    kalite_gorsel_sozluk = {}
    for _, kr in temiz_df.iterrows():
        g_u = str(kr.get("gorsel_url", "")).strip()
        k_n = tr_kucuk(str(kr.get("kalite_ad", "")).strip())
        if g_u and k_n and k_n not in kalite_gorsel_sozluk:
            kalite_gorsel_sozluk[k_n] = g_u

    temiz_df = temiz_df.sort_values(
        by=["kalite_ad", "renk_no"],
        key=lambda s: s.map(_tr_alfabetik_anahtar)
    ).reset_index(drop=True)

    satirlar = [KARTELA_KOLONLARI]
    for _, r in temiz_df.iterrows():
        r_no_val = metin_hucre_temizle(r.get("renk_no", ""))
        k_ad_val = metin_hucre_temizle(r.get("kalite_ad", ""))
        r_ad_val = metin_hucre_temizle(r.get("renk_adi", ""))
        g_url_val = metin_hucre_temizle(r.get("gorsel_url", ""))
        if not g_url_val:
            g_url_val = kalite_gorsel_sozluk.get(tr_kucuk(k_ad_val), "")
        satirlar.append([r_no_val, k_ad_val, r_ad_val, g_url_val])

    ws_kartela.clear()
    ws_kartela.update("A1", satirlar, value_input_option="USER_ENTERED")
    return _bagli_tablolarda_renk_no_guncelle(renk_no_degisimleri or {}, hedef_kalite_adi=hedef_kalite_adi)


def render_renk_eslestirme(df_eslestirme, df_kartela=None):
    if df_kartela is None:
        df_kartela = pd.DataFrame(columns=KARTELA_KOLONLARI)

    st.subheader("🎨 Kartela & Renk Tanımlama")

    krt_sekme_kodlari = ["yukle", "liste", "eslestirme"]
    krt_etiketler = {
        "yukle": "🖼️ Kartela Yükle & Renk Ekle",
        "liste": f"📋 Kayıtlı Kartelalar ({len(df_kartela)})",
        "eslestirme": f"🔗 Boyahane Eşleştirme ({len(df_eslestirme)})",
    }
    if "kartela_tanim_alt_sekme" not in st.session_state or st.session_state["kartela_tanim_alt_sekme"] not in krt_sekme_kodlari:
        st.session_state["kartela_tanim_alt_sekme"] = "yukle"

    secili_krt_sekme = st.radio(
        "Kartela Alt Sekmeleri",
        options=krt_sekme_kodlari,
        format_func=lambda k: krt_etiketler[k],
        horizontal=True,
        label_visibility="collapsed",
        key="kartela_tanim_alt_sekme",
    )

    if secili_krt_sekme == "yukle":
        st.markdown("#### 🖼️ Yüksek Çözünürlüklü Kartela Fotoğrafı Yükle")
        st.caption("Her kalite için tek bir yüksek çözünürlüklü kartela fotoğrafı yükleyin; stoktaki aynı kalite adına sahip tüm renklerle otomatik eşleşir.")

        if "kartela_kalite_sayac" not in st.session_state:
            st.session_state["kartela_kalite_sayac"] = 0

        js_kartela_foto = mobil_foto_al(
            etiket="🖼️ Galeriden / Dosyadan Seç",
            max_dim=2200,
            quality=0.92,
            max_b64_len=450000,
            key=f"tek_kalite_kartela_foto_comp_{st.session_state['kartela_kalite_sayac']}",
        )
        if js_kartela_foto is not None and js_kartela_foto.get("ts") and st.session_state.get("tek_kartela_ts") != js_kartela_foto["ts"]:
            st.session_state["tek_kartela_ts"] = js_kartela_foto["ts"]
            st.session_state["tek_kartela_bytes"] = js_kartela_foto["bytes"]
            st.rerun()

        if st.session_state.get("tek_kartela_bytes"):
            st.image(st.session_state["tek_kartela_bytes"], width=260, caption="Seçilen yüksek çözünürlüklü kartela fotoğrafı")

        kalite_haritasi = {}
        if not df_kartela.empty and "kalite_ad" in df_kartela.columns:
            for _, r in df_kartela.iterrows():
                ham_k = str(r.get("kalite_ad", "")).strip()
                if not ham_k:
                    continue
                norm_k = tr_kucuk(ham_k)
                g_val = str(r.get("gorsel_url", "")).strip() if "gorsel_url" in df_kartela.columns else ""
                if norm_k not in kalite_haritasi:
                    kalite_haritasi[norm_k] = {"orijinal": ham_k, "foto_var": bool(g_val)}
                elif g_val:
                    kalite_haritasi[norm_k]["foto_var"] = True

        mevcut_kalite_secenekleri = []
        etiket_to_kalite = {}
        for norm_k in sorted(kalite_haritasi.keys(), key=_tr_alfabetik_anahtar):
            bilgi = kalite_haritasi[norm_k]
            durum_etiket = " [✅ Kartela Yüklü]" if bilgi["foto_var"] else ""
            etiket = f"{bilgi['orijinal']}{durum_etiket}"
            mevcut_kalite_secenekleri.append(etiket)
            etiket_to_kalite[etiket] = bilgi["orijinal"]

        secenek_listesi = ["➕ Yeni Kalite Adı Yaz..."] + mevcut_kalite_secenekleri
        secilen_secenek = st.selectbox(
            "Kalite Adı (Stoktaki Kumaş İsimleri)",
            secenek_listesi,
            index=None,
            placeholder="Kalite adını yazarak arayın veya seçin...",
            key=f"kartela_kalite_secim_kutusu_{st.session_state['kartela_kalite_sayac']}",
        )

        if secilen_secenek == "➕ Yeni Kalite Adı Yaz...":
            hedef_kalite_adi = st.text_input(
                "Kalite Adı",
                placeholder="Örn: Krep Türlü, Süper Tafta...",
                key=f"kartela_yeni_kalite_input_{st.session_state['kartela_kalite_sayac']}",
            ).strip()
        elif secilen_secenek:
            hedef_kalite_adi = etiket_to_kalite.get(secilen_secenek, "").strip()
        else:
            hedef_kalite_adi = ""

        if st.button("📤 Kartelayı Yüksek Çözünürlükte Kaydet", type="primary", use_container_width=True, key="btn_tek_kartela_kaydet"):
            k_bytes = st.session_state.get("tek_kartela_bytes")
            if not k_bytes:
                st.warning("Lütfen önce yukarıdan kartela fotoğrafını çekin veya seçin.")
            elif not hedef_kalite_adi:
                st.warning("Lütfen bir Kalite Adı seçin veya yazın.")
            else:
                with st.spinner(f"'{hedef_kalite_adi}' kartelası yüksek çözünürlükte kaydediliyor..."):
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    guvenli_ad = "".join([c if c.isalnum() else "_" for c in hedef_kalite_adi]).strip("_") or "kalite"
                    g_ref = kartela_gorseli_drive_yukle(k_bytes, f"KALITE_{guvenli_ad}")

                    if not g_ref:
                        st.error("❌ Görsel kaydedilemedi. Lütfen tekrar deneyin.")
                    else:
                        norm_hedef = tr_kucuk(hedef_kalite_adi)
                        eslesen_orijinaller = []
                        if not df_kartela.empty and "kalite_ad" in df_kartela.columns:
                            for ham_k in df_kartela["kalite_ad"].dropna().astype(str):
                                if tr_kucuk(ham_k.strip()) == norm_hedef:
                                    eslesen_orijinaller.append(ham_k.strip())

                        if eslesen_orijinaller:
                            for orijinal_k in set(eslesen_orijinaller):
                                kalite_kartela_gorseli_guncelle(orijinal_k, g_ref)
                        else:
                            ws_kartela.append_row([f"KRT-{guvenli_ad.upper()}", hedef_kalite_adi, "Kartela", g_ref], value_input_option="USER_ENTERED")

                        st.session_state.pop("tek_kartela_bytes", None)
                        st.session_state["kartela_kalite_sayac"] += 1
                        drive_gorsel_bytes_getir.clear()
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ **{hedef_kalite_adi}** kartela fotoğrafı yüksek çözünürlükte kaydedildi!"
                        st.rerun()

        st.markdown("---")
        st.markdown("#### ➕ Yeni Kartela Rengi Ekle")
        r_no = st.text_input("Renk No (Benzersiz)", key="manuel_r_no")
        k_ad = st.text_input("Kalite Adı", key="manuel_k_ad")
        r_ad = st.text_input("Renk Açıklaması", key="manuel_r_ad")
        if st.button("Rengi Kaydet", use_container_width=True, key="btn_manuel_renk_kaydet"):
            if r_no and k_ad:
                if not df_kartela.empty and r_no.strip() in df_kartela["renk_no"].astype(str).values:
                    st.error("Bu Renk No zaten kayıtlı!")
                else:
                    with st.spinner("Kaydediliyor..."):
                        kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                        mevcut_g_ref = ""
                        if not df_kartela.empty and "gorsel_url" in df_kartela.columns:
                            norm_k_ad = tr_kucuk(k_ad.strip())
                            ayni_k = df_kartela[df_kartela["kalite_ad"].astype(str).apply(lambda x: tr_kucuk(x.strip()) == norm_k_ad)]
                            dolu_g = [str(x).strip() for x in ayni_k["gorsel_url"].tolist() if str(x).strip()]
                            if dolu_g:
                                mevcut_g_ref = dolu_g[0]
                        ws_kartela.append_row([r_no.strip(), k_ad.strip(), r_ad.strip(), mevcut_g_ref], value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ {r_no.strip()} - {k_ad.strip()} eklendi!"
                    st.rerun()

    elif secili_krt_sekme == "liste":
        if not df_kartela.empty:
            if "kartela_liste_rev" not in st.session_state:
                st.session_state["kartela_liste_rev"] = 0

            # İşaretli satırı belirgin sarı tonda boya
            st.markdown("""
            <style>
                div[data-testid="stDataEditor"] [role="row"]:has(input[type="checkbox"]:checked),
                div[data-testid="stDataEditor"] [role="row"]:has([aria-checked="true"]),
                div[data-testid="stDataEditor"] tr:has(input[type="checkbox"]:checked) {
                    background-color: rgba(250, 204, 21, 0.28) !important;
                }
                div[data-testid="stDataEditor"] [role="row"]:has(input[type="checkbox"]:checked) > div,
                div[data-testid="stDataEditor"] [role="row"]:has([aria-checked="true"]) > div,
                div[data-testid="stDataEditor"] tr:has(input[type="checkbox"]:checked) td {
                    background-color: rgba(250, 204, 21, 0.28) !important;
                }
            </style>
            """, unsafe_allow_html=True)

            k_tam_df = df_kartela.copy()
            for col in KARTELA_KOLONLARI:
                if col not in k_tam_df.columns:
                    k_tam_df[col] = ""
                k_tam_df[col] = k_tam_df[col].fillna("").astype(str).str.strip()

            k_tam_df = k_tam_df.sort_values(
                by=["kalite_ad", "renk_no"],
                key=lambda s: s.map(_tr_alfabetik_anahtar)
            ).reset_index(drop=True)
            k_tam_df["_satir_idx"] = k_tam_df.index

            k_ara = st.text_input("🔍 Kalite / Renk Ara", placeholder="Örn: Tafta, 5321, Siyah...", key="kartela_tablo_ara")
            if k_ara.strip():
                qk = tr_kucuk(k_ara.strip())
                k_maske = (
                    k_tam_df["renk_no"].apply(lambda x: qk in tr_kucuk(x)) |
                    k_tam_df["kalite_ad"].apply(lambda x: qk in tr_kucuk(x)) |
                    k_tam_df["renk_adi"].apply(lambda x: qk in tr_kucuk(x))
                )
            else:
                k_maske = pd.Series(True, index=k_tam_df.index)

            editor_key = f"kartela_editor_tablo_{k_ara.strip()}_{st.session_state['kartela_liste_rev']}"

            gorunen_k = k_tam_df[k_maske].copy().reset_index(drop=True)
            gorunen_k.insert(0, "sec", False)
            gorunen_k["eski_renk_no"] = gorunen_k["renk_no"]
            gorunen_k["kartela_foto_durum"] = gorunen_k["gorsel_url"].apply(lambda x: "✅ Yüklü" if str(x).strip() else "-")

            st.caption("☑️ Düzeltmek için **1 satır**, iki rengi tek renkte birleştirmek için **2 satır** işaretleyin.")
            duz_kartela = st.data_editor(
                gorunen_k[["sec", "renk_no", "kalite_ad", "renk_adi", "kartela_foto_durum", "gorsel_url", "eski_renk_no", "_satir_idx"]],
                num_rows="dynamic" if not k_ara.strip() else "fixed",
                use_container_width=True,
                hide_index=True,
                height=480,
                disabled=["kartela_foto_durum"],
                column_config={
                    "sec": st.column_config.CheckboxColumn("Seç", width="small", default=False),
                    "renk_no": st.column_config.TextColumn("Renk No *", width="small"),
                    "kalite_ad": st.column_config.TextColumn("Kalite Adı *", width="medium"),
                    "renk_adi": st.column_config.TextColumn("Renk Adı", width="medium"),
                    "kartela_foto_durum": st.column_config.TextColumn("Foto", width="small"),
                    "gorsel_url": None,
                    "eski_renk_no": None,
                    "_satir_idx": None,
                },
                key=editor_key
            )

            secili_satirlar = duz_kartela[duz_kartela["sec"] == True].copy() if "sec" in duz_kartela.columns else pd.DataFrame()

            # Seçili satırları görsel rozetle de göster
            if not secili_satirlar.empty:
                secili_etiket_list = [
                    f"🟡 **{str(r.get('renk_no', '')).strip()}** ({str(r.get('kalite_ad', '')).strip()} - {str(r.get('renk_adi', '')).strip() or '-'})"
                    for _, r in secili_satirlar.iterrows()
                ]
                st.markdown(" &nbsp;|&nbsp; ".join(secili_etiket_list))

            # --- MOBİL SATIR İŞARETLEME AKSİYON PANELİ (DÜZELT / BİRLEŞTİR / SİL) ---
            if not secili_satirlar.empty:
                with st.container(border=True):
                    if len(secili_satirlar) == 1:
                        tek_s = secili_satirlar.iloc[0]
                        hedef_idx = int(tek_s["_satir_idx"]) if pd.notna(tek_s.get("_satir_idx")) else -1
                        orijinal_kayit = k_tam_df.loc[hedef_idx] if hedef_idx in k_tam_df.index else tek_s

                        eski_r_no = str(orijinal_kayit.get("renk_no", "")).strip()
                        eski_k_ad = str(orijinal_kayit.get("kalite_ad", "")).strip()
                        eski_r_ad = str(orijinal_kayit.get("renk_adi", "")).strip()
                        eski_g_url = str(orijinal_kayit.get("gorsel_url", "")).strip()

                        st.markdown(f"#### 🛠️ Seçili Kartela: `{eski_r_no}` — {eski_k_ad} ({eski_r_ad or 'Renk adı yok'})")

                        aksiyon_secimi = st.radio(
                            "İşlem Seçin",
                            ["✏️ Düzelt", "🗑️ Sil"],
                            horizontal=True,
                            label_visibility="collapsed",
                            key=f"krt_tek_aksiyon_{hedef_idx}_{st.session_state['kartela_liste_rev']}",
                        )

                        if aksiyon_secimi == "✏️ Düzelt":
                            c_d1, c_d2 = st.columns([1, 1.4])
                            with c_d1:
                                yeni_r_no = st.text_input(
                                    "Renk No *",
                                    value=eski_r_no,
                                    key=f"krt_edit_rno_{hedef_idx}_{st.session_state['kartela_liste_rev']}",
                                ).strip()
                            with c_d2:
                                yeni_k_ad = st.text_input(
                                    "Kalite Adı *",
                                    value=eski_k_ad,
                                    key=f"krt_edit_kad_{hedef_idx}_{st.session_state['kartela_liste_rev']}",
                                ).strip()
                            yeni_r_ad = st.text_input(
                                "Renk Adı / Açıklaması",
                                value=eski_r_ad,
                                key=f"krt_edit_rad_{hedef_idx}_{st.session_state['kartela_liste_rev']}",
                            ).strip()

                            if st.button("💾 Düzeltmeyi Kaydet", type="primary", use_container_width=True, key=f"btn_krt_tek_duzelt_{hedef_idx}"):
                                if not yeni_r_no or not yeni_k_ad:
                                    st.error("❌ Renk No ve Kalite Adı boş bırakılamaz.")
                                else:
                                    diger_kayitlar = k_tam_df[k_tam_df["_satir_idx"] != hedef_idx].copy()
                                    cakisan = diger_kayitlar[diger_kayitlar["renk_no"].apply(lambda x: tr_kucuk(x) == tr_kucuk(yeni_r_no))]
                                    if not cakisan.empty:
                                        st.error(f"❌ **{yeni_r_no}** Renk No başka bir satırda zaten kayıtlı!")
                                    else:
                                        with st.spinner("Kartela güncelleniyor..."):
                                            guncel_satir = pd.DataFrame([{
                                                "renk_no": yeni_r_no,
                                                "kalite_ad": yeni_k_ad,
                                                "renk_adi": yeni_r_ad,
                                                "gorsel_url": eski_g_url,
                                            }])
                                            yeni_tam = pd.concat([diger_kayitlar[KARTELA_KOLONLARI], guncel_satir], ignore_index=True)
                                            degisim_map = {eski_r_no: yeni_r_no} if (eski_r_no and yeni_r_no and eski_r_no != yeni_r_no) else {}
                                            bagli_ozet = _kartela_sheets_yaz(yeni_tam, degisim_map)

                                        st.session_state["kartela_liste_rev"] += 1
                                        onbellegi_temizle()
                                        ek_notlar = []
                                        if bagli_ozet.get("toplar"):
                                            ek_notlar.append(f"{bagli_ozet['toplar']} top")
                                        if bagli_ozet.get("eslestirme"):
                                            ek_notlar.append(f"{bagli_ozet['eslestirme']} boyahane eşleştirmesi")
                                        if bagli_ozet.get("sevkiyat"):
                                            ek_notlar.append(f"{bagli_ozet['sevkiyat']} sevkiyat satırı")
                                        bagli_mesaj = f" (Bağlı kayıtlarda güncellenen: {', '.join(ek_notlar)})" if ek_notlar else ""
                                        st.session_state["basari_mesaji"] = f"✅ **{yeni_r_no} - {yeni_k_ad}** güncellendi!{bagli_mesaj}"
                                        st.rerun()

                        else:
                            st.warning(f"⚠️ **{eski_r_no} — {eski_k_ad} ({eski_r_ad})** kartela kaydı kalıcı olarak silinecek. Onaylıyor musunuz?")
                            b_sil1, b_sil2 = st.columns(2)
                            with b_sil1:
                                if st.button("🗑️ Evet, Kalıcı Sil", type="primary", use_container_width=True, key=f"btn_krt_tek_sil_onay_{hedef_idx}"):
                                    with st.spinner("Kartela kaydı siliniyor..."):
                                        kalan_df = k_tam_df[k_tam_df["_satir_idx"] != hedef_idx][KARTELA_KOLONLARI].copy()
                                        _kartela_sheets_yaz(kalan_df)
                                    st.session_state["kartela_liste_rev"] += 1
                                    onbellegi_temizle()
                                    st.session_state["basari_mesaji"] = f"🗑️ **{eski_r_no} - {eski_k_ad}** karteladan silindi!"
                                    st.rerun()
                            with b_sil2:
                                if st.button("↩️ Vazgeç", use_container_width=True, key=f"btn_krt_tek_sil_iptal_{hedef_idx}"):
                                    st.session_state["kartela_liste_rev"] += 1
                                    st.rerun()

                    elif len(secili_satirlar) == 2:
                        s1 = secili_satirlar.iloc[0]
                        s2 = secili_satirlar.iloc[1]
                        idx1 = int(s1["_satir_idx"]) if pd.notna(s1.get("_satir_idx")) else -1
                        idx2 = int(s2["_satir_idx"]) if pd.notna(s2.get("_satir_idx")) else -2
                        kayit1 = k_tam_df.loc[idx1] if idx1 in k_tam_df.index else s1
                        kayit2 = k_tam_df.loc[idx2] if idx2 in k_tam_df.index else s2

                        r1_no = str(kayit1.get("renk_no", "")).strip()
                        r1_kal = str(kayit1.get("kalite_ad", "")).strip()
                        r1_ad = str(kayit1.get("renk_adi", "")).strip()

                        r2_no = str(kayit2.get("renk_no", "")).strip()
                        r2_kal = str(kayit2.get("kalite_ad", "")).strip()
                        r2_ad = str(kayit2.get("renk_adi", "")).strip()

                        st.markdown(f"#### 🔗 2 Renk Seçildi: `{r1_no}` ({r1_kal}) & `{r2_no}` ({r2_kal})")

                        iki_aksiyon = st.radio(
                            "2 Satır İşlemi",
                            ["🔗 Tek Renkte Birleştir", "🗑️ İkisini Birden Sil"],
                            horizontal=True,
                            label_visibility="collapsed",
                            key=f"krt_iki_aksiyon_{idx1}_{idx2}_{st.session_state['kartela_liste_rev']}",
                        )

                        if iki_aksiyon == "🔗 Tek Renkte Birleştir":
                            hareket_map = _renk_hareket_sayilari_getir([r1_no, r2_no])
                            h1 = hareket_map.get(r1_no, {"toplar": 0, "eslestirme": 0, "sevkiyat": 0, "toplam": 0})
                            h2 = hareket_map.get(r2_no, {"toplar": 0, "eslestirme": 0, "sevkiyat": 0, "toplam": 0})

                            def _hareket_ozet_metin(h):
                                if h["toplam"] == 0:
                                    return "⚪ Hareket YOK (0 kayıt)"
                                parcalar = []
                                if h["toplar"]:
                                    parcalar.append(f"{h['toplar']} top")
                                if h["eslestirme"]:
                                    parcalar.append(f"{h['eslestirme']} eşleştirme")
                                if h["sevkiyat"]:
                                    parcalar.append(f"{h['sevkiyat']} sevkiyat")
                                return f"🟢 Hareket VAR ({', '.join(parcalar)})"

                            st.info(
                                f"• **{r1_no}** ({r1_kal} - {r1_ad or '-'}): {_hareket_ozet_metin(h1)}\n\n"
                                f"• **{r2_no}** ({r2_kal} - {r2_ad or '-'}): {_hareket_ozet_metin(h2)}"
                            )

                            # Biri hareketli diğeri hareketsizse otomatik hareketli olanı ana renk seç
                            varsayilan_ana_idx = 0
                            if h1["toplam"] == 0 and h2["toplam"] > 0:
                                varsayilan_ana_idx = 1
                                st.success(f"💡 Otomatik kural: **{r2_no}** hareketli, **{r1_no}** hareketsiz olduğu için **'{r2_no}'** ana renk olarak seçildi.")
                            elif h2["toplam"] == 0 and h1["toplam"] > 0:
                                varsayilan_ana_idx = 0
                                st.success(f"💡 Otomatik kural: **{r1_no}** hareketli, **{r2_no}** hareketsiz olduğu için **'{r1_no}'** ana renk olarak seçildi.")
                            elif h1["toplam"] > 0 and h2["toplam"] > 0:
                                st.warning("⚠️ Her iki renkte de hareket mevcut! Kalacak ana rengi seçtiğinizde diğer rengin tüm topları, eşleştirmeleri ve sevkiyatları ana renge aktarılacaktır.")

                            secenek_1 = f"{r1_no} — {r1_kal} ({r1_ad or '-'})"
                            secenek_2 = f"{r2_no} — {r2_kal} ({r2_ad or '-'})"

                            kalacak_secim = st.radio(
                                "Hangi renk KALSIN? (Diğeri silinip buna birleştirilecek)",
                                [secenek_1, secenek_2],
                                index=varsayilan_ana_idx,
                                key=f"krt_birlestir_ana_{idx1}_{idx2}_{st.session_state['kartela_liste_rev']}",
                            )

                            if kalacak_secim == secenek_1:
                                ana_idx, sil_idx = idx1, idx2
                                ana_kayit, sil_kayit = kayit1, kayit2
                            else:
                                ana_idx, sil_idx = idx2, idx1
                                ana_kayit, sil_kayit = kayit2, kayit1

                            ana_no = str(ana_kayit.get("renk_no", "")).strip()
                            ana_kal = str(ana_kayit.get("kalite_ad", "")).strip()
                            sil_no = str(sil_kayit.get("renk_no", "")).strip()
                            sil_kal = str(sil_kayit.get("kalite_ad", "")).strip()

                            b_bir1, b_bir2 = st.columns(2)
                            with b_bir1:
                                if st.button(f"🔗 Birleştir ({sil_no} → {ana_no})", type="primary", use_container_width=True, key=f"btn_krt_birlestir_onay_{idx1}_{idx2}"):
                                    with st.spinner(f"'{sil_no}' kaydı '{ana_no}' rengine birleştiriliyor..."):
                                        kalan_df = k_tam_df[k_tam_df["_satir_idx"] != sil_idx][KARTELA_KOLONLARI].copy()
                                        # Ana rengin görseli yoksa silinen rengin görselini aktar
                                        ana_g = str(ana_kayit.get("gorsel_url", "")).strip()
                                        sil_g = str(sil_kayit.get("gorsel_url", "")).strip()
                                        if not ana_g and sil_g:
                                            kalan_df.loc[kalan_df["renk_no"] == ana_no, "gorsel_url"] = sil_g

                                        bagli_ozet = _kartela_sheets_yaz(
                                            kalan_df,
                                            renk_no_degisimleri={sil_no: ana_no},
                                            hedef_kalite_adi=ana_kal,
                                        )
                                    st.session_state["kartela_liste_rev"] += 1
                                    onbellegi_temizle()
                                    ek_notlar = []
                                    if bagli_ozet.get("toplar"):
                                        ek_notlar.append(f"{bagli_ozet['toplar']} top")
                                    if bagli_ozet.get("eslestirme"):
                                        ek_notlar.append(f"{bagli_ozet['eslestirme']} boyahane eşleştirmesi")
                                    if bagli_ozet.get("sevkiyat"):
                                        ek_notlar.append(f"{bagli_ozet['sevkiyat']} sevkiyat satırı")
                                    aktarim_mesaj = f" (Aktarılan kayıt: {', '.join(ek_notlar)})" if ek_notlar else " (Hareketsiz renk temizlendi)"
                                    st.session_state["basari_mesaji"] = f"🔗 **{sil_no} ({sil_kal})** rengi **{ana_no} ({ana_kal})** renginde birleştirildi!{aktarim_mesaj}"
                                    st.rerun()
                            with b_bir2:
                                if st.button("↩️ Vazgeç", use_container_width=True, key=f"btn_krt_birlestir_iptal_{idx1}_{idx2}"):
                                    st.session_state["kartela_liste_rev"] += 1
                                    st.rerun()

                        else:
                            b_2sil1, b_2sil2 = st.columns(2)
                            with b_2sil1:
                                if st.button("🗑️ Seçili 2 Rengi Sil", type="primary", use_container_width=True, key=f"btn_krt_iki_sil_{idx1}_{idx2}"):
                                    with st.spinner("Seçili 2 kartela kaydı siliniyor..."):
                                        kalan_df = k_tam_df[~k_tam_df["_satir_idx"].isin({idx1, idx2})][KARTELA_KOLONLARI].copy()
                                        _kartela_sheets_yaz(kalan_df)
                                    st.session_state["kartela_liste_rev"] += 1
                                    onbellegi_temizle()
                                    st.session_state["basari_mesaji"] = f"🗑️ **{r1_no}** ve **{r2_no}** karteladan silindi!"
                                    st.rerun()
                            with b_2sil2:
                                if st.button("↩️ Seçimi Temizle", use_container_width=True, key=f"btn_krt_iki_iptal_{idx1}_{idx2}"):
                                    st.session_state["kartela_liste_rev"] += 1
                                    st.rerun()

                    else:
                        silinecek_idx_set = {int(x) for x in secili_satirlar["_satir_idx"].dropna().tolist()}
                        ornek_etiketler = [
                            f"{str(r.get('renk_no', '')).strip()} ({str(r.get('kalite_ad', '')).strip()})"
                            for _, r in secili_satirlar.head(4).iterrows()
                        ]
                        ek_sayi_not = f" ve +{len(secili_satirlar) - 4} kayıt daha" if len(secili_satirlar) > 4 else ""
                        st.markdown(f"#### 🗑️ Toplu Silme: **{len(secili_satirlar)}** kartela seçildi")
                        st.caption(f"Seçilenler: {', '.join(ornek_etiketler)}{ek_sayi_not} (Düzeltmek için 1, birleştirmek için 2 satır işaretleyin.)")
                        b_tsil1, b_tsil2 = st.columns(2)
                        with b_tsil1:
                            if st.button(f"🗑️ Seçili {len(secili_satirlar)} Kaydı Sil", type="primary", use_container_width=True, key="btn_krt_toplu_sil_onay"):
                                with st.spinner(f"{len(secili_satirlar)} kartela kaydı siliniyor..."):
                                    kalan_df = k_tam_df[~k_tam_df["_satir_idx"].isin(silinecek_idx_set)][KARTELA_KOLONLARI].copy()
                                    _kartela_sheets_yaz(kalan_df)
                                st.session_state["kartela_liste_rev"] += 1
                                onbellegi_temizle()
                                st.session_state["basari_mesaji"] = f"🗑️ Seçili **{len(secili_satirlar)}** kartela kaydı silindi!"
                                st.rerun()
                        with b_tsil2:
                            if st.button("↩️ Seçimi Temizle", use_container_width=True, key="btn_krt_toplu_sil_iptal"):
                                st.session_state["kartela_liste_rev"] += 1
                                st.rerun()

            if st.button("💾 Tablodaki Tüm Değişiklikleri Kaydet", type="secondary" if not secili_satirlar.empty else "primary", use_container_width=True, key="btn_kartela_liste_kaydet"):
                diger_k = k_tam_df[~k_maske][KARTELA_KOLONLARI].copy()

                renk_no_degisimleri = {}
                for _, dr in duz_kartela.iterrows():
                    eski_r = str(dr.get("eski_renk_no", "") or "").strip()
                    yeni_r = str(dr.get("renk_no", "") or "").strip()
                    if eski_r and yeni_r and eski_r != yeni_r:
                        renk_no_degisimleri[eski_r] = yeni_r

                guncel_k = duz_kartela[["renk_no", "kalite_ad", "renk_adi", "gorsel_url"]].copy()
                for col in KARTELA_KOLONLARI:
                    guncel_k[col] = guncel_k[col].fillna("").astype(str).str.strip()

                guncel_k = guncel_k[(guncel_k["renk_no"] != "") & (guncel_k["kalite_ad"] != "")].reset_index(drop=True)
                birlesik_k = pd.concat([diger_k, guncel_k], ignore_index=True)

                renk_no_norm_list = [tr_kucuk(x) for x in birlesik_k["renk_no"].tolist() if x]
                tekrar_edenler = sorted({x for x in birlesik_k["renk_no"].tolist() if renk_no_norm_list.count(tr_kucuk(x)) > 1})
                if tekrar_edenler:
                    st.error(f"❌ Aynı Renk No birden fazla kez kullanılamaz: **{', '.join(tekrar_edenler)}**")
                else:
                    with st.spinner("Kartela ve bağlı kayıtlar Google Sheets'e kaydediliyor..."):
                        bagli_ozet = _kartela_sheets_yaz(birlesik_k, renk_no_degisimleri)

                    st.session_state["kartela_liste_rev"] += 1
                    onbellegi_temizle()
                    ek_notlar = []
                    if bagli_ozet.get("toplar"):
                        ek_notlar.append(f"{bagli_ozet['toplar']} top")
                    if bagli_ozet.get("eslestirme"):
                        ek_notlar.append(f"{bagli_ozet['eslestirme']} boyahane eşleştirmesi")
                    if bagli_ozet.get("sevkiyat"):
                        ek_notlar.append(f"{bagli_ozet['sevkiyat']} sevkiyat satırı")

                    bagli_mesaj = f" (Bağlı kayıtlarda güncellenen: {', '.join(ek_notlar)})" if ek_notlar else ""
                    st.session_state["basari_mesaji"] = f"✅ Kartela ve renk değişiklikleri başarıyla kaydedildi!{bagli_mesaj}"
                    st.rerun()
        else:
            st.info("Henüz kayıtlı kartela rengi yok.")

    elif secili_krt_sekme == "eslestirme":
        esl_df = df_eslestirme[ESLESTIRME_KOLONLARI].copy() if not df_eslestirme.empty else pd.DataFrame(columns=ESLESTIRME_KOLONLARI)
        for col in ESLESTIRME_KOLONLARI:
            esl_df[col] = esl_df[col].fillna("").astype(str)

        esl_df = esl_df.sort_values(
            by=["boyahane", "boyahane_kodu"],
            key=lambda s: s.map(_tr_alfabetik_anahtar)
        ).reset_index(drop=True)

        esl_ara = st.text_input("🔍 Eşleştirme Ara (Boyahane / Kod / Renk No)", placeholder="Filtrelemek için yazın...", key="esl_tablo_ara")
        if esl_ara.strip():
            qe = tr_kucuk(esl_ara.strip())
            esl_maske = (
                esl_df["boyahane"].apply(lambda x: qe in tr_kucuk(x)) |
                esl_df["boyahane_kodu"].apply(lambda x: qe in tr_kucuk(x)) |
                esl_df["renk_no"].apply(lambda x: qe in tr_kucuk(x))
            )
        else:
            esl_maske = pd.Series(True, index=esl_df.index)

        gorunen_esl = esl_df[esl_maske].reset_index(drop=True)
        duz_esl = st.data_editor(
            gorunen_esl,
            num_rows="dynamic" if not esl_ara.strip() else "fixed",
            use_container_width=True,
            hide_index=True,
            height=520,
            column_config={
                "boyahane": st.column_config.TextColumn("Boyahane"),
                "boyahane_kodu": st.column_config.TextColumn("Boyahane Renk Kodu"),
                "renk_no": st.column_config.TextColumn("Bizim Kartela Renk No"),
            },
            key=f"eslestirme_editor_tablo_{esl_ara.strip()}"
        )
        if st.button("💾 Renk Eşleştirmelerini Kaydet", use_container_width=True, key="btn_eslestirme_kaydet"):
            diger_e = esl_df[~esl_maske][ESLESTIRME_KOLONLARI].copy()
            temiz_e = duz_esl[duz_esl["boyahane_kodu"].notna() & (duz_esl["boyahane_kodu"].astype(str).str.strip() != "")]
            birlesik_e = pd.concat([diger_e, temiz_e], ignore_index=True)
            satirlar = [ESLESTIRME_KOLONLARI] + [
                [
                    metin_hucre_temizle(r.get("boyahane", "")),
                    metin_hucre_temizle(r.get("boyahane_kodu", "")),
                    metin_hucre_temizle(r.get("renk_no", "")),
                ]
                for _, r in birlesik_e.iterrows()
            ]
            ws_eslestirme.clear()
            ws_eslestirme.update("A1", satirlar, value_input_option="USER_ENTERED")
            onbellegi_temizle()
            st.session_state["basari_mesaji"] = "✅ Boyahane renk eşleştirmeleri güncellendi!"
            st.rerun()


def render_ozet_kartela_musteriler(df_kartela, df_toplar, df_musteriler, df_kullanicilar, df_katalog_giris=None, admin_mi=True):
    if df_katalog_giris is None:
        df_katalog_giris = pd.DataFrame(columns=KATALOG_GIRIS_KOLONLARI)

    sekme_kodlari = ["ozet", "log", "musteri"]
    if admin_mi:
        sekme_kodlari.append("yetki")

    etiket_haritasi = {
        "ozet": "📦 Anlık Depo Özeti",
        "log": f"👁️ Katalog Logları ({len(df_katalog_giris)})",
        "musteri": f"👥 Müşteri Havuzu ({len(df_musteriler)})",
        "yetki": "🔐 Kullanıcı & Yetki",
    }

    if "ozet_musteri_aktif_alt_sekme" not in st.session_state or st.session_state["ozet_musteri_aktif_alt_sekme"] not in sekme_kodlari:
        st.session_state["ozet_musteri_aktif_alt_sekme"] = "ozet"

    secili_alt_sekme = st.radio(
        "Bölüm Seçin",
        options=sekme_kodlari,
        format_func=lambda k: etiket_haritasi[k],
        horizontal=True,
        label_visibility="collapsed",
        key="ozet_musteri_aktif_alt_sekme",
    )

    # 1. SEKME: ANLIK DEPO ÖZETİ
    if secili_alt_sekme == "ozet":
        st.subheader("📦 Anlık Depo Özeti")
        if not df_kartela.empty:
            df_kartela = df_kartela.copy()
            df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
            if not df_toplar.empty:
                dep = df_toplar[df_toplar["durum"] == "Depoda"].copy()
                dep["renk_no"] = dep["renk_no"].astype(str)
                dep["metre"] = dep["metre"].apply(sayi_temizle)
                dep["kg"] = dep["kg"].apply(sayi_temizle)
                grp = dep.groupby("renk_no", as_index=False).agg(Top=("id", "count"), Metre=("metre", "sum"), Kg=("kg", "sum"))
                stok_ozet = df_kartela[["renk_no", "kalite_ad", "renk_adi"]].merge(grp, on="renk_no", how="left").fillna(0)
            else:
                stok_ozet = df_kartela[["renk_no", "kalite_ad", "renk_adi"]].copy()
                stok_ozet["Top"], stok_ozet["Metre"], stok_ozet["Kg"] = 0, 0.0, 0.0
            stok_ozet["Kartela"] = df_kartela["gorsel_url"].apply(lambda x: "✅ Var" if str(x).strip() else "-") if "gorsel_url" in df_kartela.columns else "-"
            stok_ozet = stok_ozet.sort_values(by="kalite_ad", key=lambda s: s.map(_tr_alfabetik_anahtar))

            fc1, fc2 = st.columns([2, 1])
            with fc1:
                ozet_kalite_sec = st.selectbox(
                    "Kalite Filtrele",
                    ["Tümü"] + sorted(stok_ozet["kalite_ad"].astype(str).unique().tolist(), key=_tr_alfabetik_anahtar),
                    key="ozet_kalite_filtre"
                )
            with fc2:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                sadece_stoklu = st.checkbox("Sadece Depoda Olanlar", value=False, key="ozet_sadece_stoklu")

            if ozet_kalite_sec != "Tümü":
                stok_ozet = stok_ozet[stok_ozet["kalite_ad"] == ozet_kalite_sec]
            if sadece_stoklu:
                stok_ozet = stok_ozet[stok_ozet["Metre"] > 0]

            # Tek Bakışta Özet Metrik Kartları
            om1, om2, om3, om4 = st.columns(4)
            om1.metric("Stoklu Renk", f"{int((stok_ozet['Metre'] > 0).sum())} / {len(stok_ozet)}")
            om2.metric("Toplam Top", f"{int(stok_ozet['Top'].sum())} Top")
            om3.metric("Toplam Metre", f"{float(stok_ozet['Metre'].sum()):,.2f} mt")
            om4.metric("Toplam Kilo", f"{float(stok_ozet['Kg'].sum()):,.2f} kg")

            st.caption("↕️ Sıralamak için doğrudan tablo başlıklarına dokunun.")
            st.dataframe(
                stok_ozet.reset_index(drop=True),
                use_container_width=True,
                hide_index=True,
                height=520,
                column_config={
                    "renk_no": st.column_config.TextColumn("Renk No", width="small"),
                    "kalite_ad": st.column_config.TextColumn("Kalite Adı", width="medium"),
                    "renk_adi": st.column_config.TextColumn("Renk Adı", width="medium"),
                    "Top": st.column_config.NumberColumn("Top", format="%d", width="small"),
                    "Metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", width="small"),
                    "Kg": st.column_config.NumberColumn("Kg", format="%.2f", width="small"),
                    "Kartela": st.column_config.TextColumn("Kartela", width="small"),
                },
            )

    # 2. SEKME: MÜŞTERİ CANLI STOK KATALOĞU ERİŞİM & GİRİŞ LOGLARI
    elif secili_alt_sekme == "log":
        st.subheader("👁️ Müşteri Canlı Stok Kataloğu — Erişim & Giriş Logları")
        katalog_url = "https://haccarstok-sevkiyat.streamlit.app/?musteri=1"
        st.caption(f"🌐 Canlı katalog adresi: **{katalog_url}**")

        log_alt_kodlar = ["loglar", "davetler"]
        log_alt_etiketler = {
            "loglar": f"🕒 Giriş Logları ({len(df_katalog_giris)})",
            "davetler": "🔑 Tanımlı Şifreler & Davet",
        }
        if "katalog_log_alt_sekme" not in st.session_state or st.session_state["katalog_log_alt_sekme"] not in log_alt_kodlar:
            st.session_state["katalog_log_alt_sekme"] = "loglar"

        secili_log_alt = st.radio(
            "Katalog Log Alt Sekmesi",
            options=log_alt_kodlar,
            format_func=lambda k: log_alt_etiketler[k],
            horizontal=True,
            label_visibility="collapsed",
            key="katalog_log_alt_sekme",
        )

        if secili_log_alt == "loglar":
            if df_katalog_giris.empty:
                st.info("Henüz katalog giriş kaydı bulunmuyor. Müşteriler `?musteri=1` linkinden giriş yaptığında tarih ve saat burada listelenecektir.")
            else:
                log_df = df_katalog_giris.copy()
                for col in KATALOG_GIRIS_KOLONLARI:
                    if col not in log_df.columns:
                        log_df[col] = ""
                    log_df[col] = log_df[col].fillna("").astype(str)

                log_ters = log_df.iloc[::-1].reset_index(drop=True)

                log_ara = st.text_input(
                    "🔍 Loglarda Firma veya Tarih Ara",
                    placeholder="Örn: Genç Ümit, 28.12...",
                    key="katalog_log_mobil_ara",
                )
                if log_ara.strip():
                    ql = tr_kucuk(log_ara.strip())
                    log_ters = log_ters[
                        log_ters["firma_adi"].apply(lambda x: ql in tr_kucuk(x)) |
                        log_ters["tarih_saat"].apply(lambda x: ql in tr_kucuk(x)) |
                        log_ters["telefon"].apply(lambda x: ql in tr_kucuk(x))
                    ].reset_index(drop=True)

                toplam_log = len(log_ters)
                if toplam_log == 0:
                    st.warning("Aramaya uygun giriş logu bulunamadı.")
                else:
                    st.caption(f"Toplam **{toplam_log}** giriş kaydı (en yeniden eskiye)")
                    tum_loglari_goster = st.checkbox(
                        f"Tüm kayıtları göster ({toplam_log} kayıt)",
                        value=False,
                        key="katalog_log_tumu_goster",
                    )
                    gosterilecek_loglar = log_ters if tum_loglari_goster else log_ters.head(20)

                    for _, lr in gosterilecek_loglar.iterrows():
                        gid = str(lr.get("giris_id", "")).strip()
                        lfirma = str(lr.get("firma_adi", "")).strip() or "Bilinmeyen Firma"
                        lzaman = str(lr.get("tarih_saat", "")).strip()
                        ltel = str(lr.get("telefon", "")).strip()
                        ldurum = str(lr.get("kayitli_cari_durumu", "")).strip() or "⏳ Bekliyor"
                        onayli_mi = ldurum.startswith("✅")

                        with st.container(border=True):
                            st.markdown(f"**{lfirma}** &nbsp; `{ldurum}`")
                            alt_bilgi = f"🕒 {lzaman}" + (f"  •  📞 {ltel}" if ltel else "")
                            st.caption(alt_bilgi)

                            if not onayli_mi and admin_mi:
                                if st.button("✅ Girişi Onayla", key=f"btn_kat_onay_{gid}_{lzaman}", use_container_width=True):
                                    kolonlari_tamamla(ws_katalog_giris, KATALOG_GIRIS_KOLONLARI)
                                    tum_log_satirlar = ws_katalog_giris.get_all_values()
                                    if len(tum_log_satirlar) > 1:
                                        basliklar = [h.strip() for h in tum_log_satirlar[0]]
                                        id_idx = basliklar.index("giris_id") if "giris_id" in basliklar else 0
                                        z_idx = basliklar.index("tarih_saat") if "tarih_saat" in basliklar else 1
                                        d_idx = basliklar.index("kayitli_cari_durumu") if "kayitli_cari_durumu" in basliklar else 4
                                        for r_i in range(1, len(tum_log_satirlar)):
                                            s_row = tum_log_satirlar[r_i]
                                            s_id = str(s_row[id_idx]).strip() if len(s_row) > id_idx else ""
                                            s_z = str(s_row[z_idx]).strip() if len(s_row) > z_idx else ""
                                            if (gid and s_id == gid) or (not gid and s_z == lzaman):
                                                ws_katalog_giris.update_cell(r_i + 1, d_idx + 1, "✅ Onaylı")
                                                break
                                    onbellegi_temizle()
                                    st.session_state["basari_mesaji"] = f"✅ '{lfirma}' katalog girişi onaylandı!"
                                    st.rerun()

        elif secili_log_alt == "davetler":
            if not df_musteriler.empty and "portal_sifre" in df_musteriler.columns:
                sifreli_df = df_musteriler[df_musteriler["portal_sifre"].fillna("").astype(str).str.strip() != ""].copy()
                if sifreli_df.empty:
                    st.info("Henüz katalog şifresi tanımlanmış müşteri yok. Müşteri Havuzu sekmesinden '🔑 Katalog Şifresi' yazıp kaydedebilirsiniz.")
                else:
                    sifreli_df = sifreli_df.sort_values(
                        by="firma_adi",
                        key=lambda s: s.map(_tr_alfabetik_anahtar)
                    ).reset_index(drop=True)
                    for _, sr in sifreli_df.iterrows():
                        f_isim = str(sr.get("firma_adi", "")).strip()
                        f_sifre = str(sr.get("portal_sifre", "")).strip()
                        if f_sifre.endswith(".0") and f_sifre[:-2].isdigit():
                            f_sifre = f_sifre[:-2]
                        f_durum = str(sr.get("portal_durum", "Aktif")).strip() or "Aktif"
                        f_tel = str(sr.get("telefon", "")).strip()
                        f_izinli = str(sr.get("izinli_kaliteler", "")).strip()
                        durum_rozet = "✅ Aktif" if tr_kucuk(f_durum) != "pasif" else "⛔ Pasif"
                        sifre_metin = "🔒 Eski Şifre" if f_sifre.lower().startswith("sha256:") else f_sifre

                        with st.container(border=True):
                            st.markdown(f"**{f_isim}** &nbsp; `{durum_rozet}`")
                            bilgi_parcalari = [f"🔑 Şifre: **{sifre_metin}**"]
                            if f_tel:
                                bilgi_parcalari.append(f"📞 {f_tel}")
                            bilgi_parcalari.append(f"🧵 Kaliteler: **{f_izinli}**" if f_izinli else "🧵 Kaliteler: **Tümü**")
                            st.caption("  •  ".join(bilgi_parcalari))

                            goster_sifre = "(Mevcut şifreniz)" if f_sifre.lower().startswith("sha256:") else f_sifre
                            davet_mesaji = (
                                f"Merhaba {f_isim},\n"
                                f"Haccar Tekstil canlı kumaş kataloğu ve anlık depo stoklarımıza aşağıdaki link ve şifre ile erişebilirsiniz:\n\n"
                                f"🔗 Link: {katalog_url}\n"
                                f"🔑 Şifreniz: {goster_sifre}"
                            )
                            rakam_tel = "".join([c for c in f_tel if c.isdigit()])
                            if rakam_tel.startswith("0"):
                                rakam_tel = "9" + rakam_tel
                            elif len(rakam_tel) == 10:
                                rakam_tel = "90" + rakam_tel
                            wa_href = f"https://wa.me/{rakam_tel}?text={urllib.parse.quote(davet_mesaji)}" if rakam_tel else f"https://wa.me/?text={urllib.parse.quote(davet_mesaji)}"
                            st.link_button("📲 WhatsApp ile Davet Gönder", wa_href, use_container_width=True)
            else:
                st.info("Müşteri tablosu yüklenemedi.")

    # 3. SEKME: KAYITLI MÜŞTERİ HAVUZU
    elif secili_alt_sekme == "musteri":
        st.subheader("👥 Kayıtlı Müşteri Havuzu (Sevk Adresi, Telefon & Katalog Şifresi)")

        tum_kalite_adlari = []
        if not df_kartela.empty and "kalite_ad" in df_kartela.columns:
            gorulen_norm = set()
            for ham_k in df_kartela["kalite_ad"].dropna().astype(str):
                k_temiz = " ".join(ham_k.strip().split())
                if k_temiz and tr_kucuk(k_temiz) not in gorulen_norm:
                    gorulen_norm.add(tr_kucuk(k_temiz))
                    tum_kalite_adlari.append(k_temiz)
            tum_kalite_adlari.sort(key=_tr_alfabetik_anahtar)

        def musteri_filtrele(df_kaynak, arama_str, erisim_secimi="Tümü"):
            if df_kaynak.empty:
                return df_kaynak, pd.Series(dtype=bool)

            df_islem = df_kaynak.sort_values(
                by="firma_adi",
                key=lambda s: s.map(_tr_alfabetik_anahtar)
            ).reset_index(drop=True)
            maske = pd.Series(True, index=df_islem.index)

            if erisim_secimi == "Aktif" and "portal_durum" in df_islem.columns:
                maske &= (df_islem["portal_durum"].str.strip() == "Aktif")
            elif erisim_secimi == "Pasif" and "portal_durum" in df_islem.columns:
                maske &= (df_islem["portal_durum"].str.strip() == "Pasif")
            elif erisim_secimi == "Şifresi Tanımlı" and "portal_sifre" in df_islem.columns:
                maske &= (df_islem["portal_sifre"].str.strip() != "")
            elif erisim_secimi == "Kalite Kısıtlı" and "izinli_kaliteler" in df_islem.columns:
                maske &= (df_islem["izinli_kaliteler"].str.strip() != "")

            if arama_str.strip():
                q = tr_kucuk(arama_str.strip())
                arama_m = pd.Series(False, index=df_islem.index)
                for col in ["firma_adi", "telefon", "adres", "il", "ilce", "vergi_no", "izinli_kaliteler"]:
                    if col in df_islem.columns:
                        arama_m |= df_islem[col].fillna("").astype(str).apply(lambda x: q in tr_kucuk(x))
                maske &= arama_m

            return df_islem, maske

        if admin_mi:
            mus_alt_secenekler = ["liste", "kalite_yetki", "ekle"]
            mus_alt_etiketler = {
                "liste": f"📋 Müşteri Listesi ({len(df_musteriler)} Cari)",
                "kalite_yetki": "🧵 Müşteriye Özel Stok Kalitesi",
                "ekle": "➕ Yeni Müşteri / Excel Yükle",
            }
            if "musteri_havuzu_alt_sekme" not in st.session_state or st.session_state["musteri_havuzu_alt_sekme"] not in mus_alt_secenekler:
                st.session_state["musteri_havuzu_alt_sekme"] = "liste"

            secili_mus_alt = st.radio(
                "Müşteri İşlemi",
                options=mus_alt_secenekler,
                format_func=lambda k: mus_alt_etiketler[k],
                horizontal=True,
                label_visibility="collapsed",
                key="musteri_havuzu_alt_sekme",
            )

            if secili_mus_alt == "liste":
                mc1, mc2 = st.columns([2, 1])
                with mc1:
                    musteri_arama = st.text_input("🔍 Müşteri Ara", placeholder="Firma, tel, adres, il, kalite...", key="musteri_havuzu_arama")
                with mc2:
                    musteri_erisim_f = st.selectbox(
                        "Erişim Filtresi",
                        ["Tümü", "Aktif", "Pasif", "Şifresi Tanımlı", "Kalite Kısıtlı"],
                        key="musteri_havuzu_erisim_f"
                    )

                gosterim_k = [
                    "firma_adi", "telefon", "portal_sifre", "portal_durum",
                    "izinli_kaliteler", "adres", "ilce", "il", "eposta",
                    "vergi_dairesi", "vergi_no", "not"
                ]
                mus_ham_df = df_musteriler.copy() if not df_musteriler.empty else pd.DataFrame(columns=MUSTERI_KOLONLARI)
                for col in MUSTERI_KOLONLARI:
                    if col not in mus_ham_df.columns:
                        mus_ham_df[col] = ""
                    mus_ham_df[col] = mus_ham_df[col].fillna("").astype(str)
                mus_ham_df = mus_ham_df[gosterim_k].reset_index(drop=True)

                mus_tam_df, mus_maske = musteri_filtrele(mus_ham_df, musteri_arama, musteri_erisim_f)
                filtre_aktif_mi = bool(musteri_arama.strip() or musteri_erisim_f != "Tümü")
                if filtre_aktif_mi:
                    st.caption(f"🔎 Filtre sonucu: **{int(mus_maske.sum())}** / {len(mus_tam_df)} müşteri gösteriliyor.")

                st.caption("💡 **İzinli Kaliteler** sütunu boş bırakılan müşteriler tüm stokları görür; virgülle kalite adı yazılanlar sadece o kaliteleri görür.")
                gorunen_mus_df = mus_tam_df[mus_maske].reset_index(drop=True)
                duz_m = st.data_editor(
                    gorunen_mus_df,
                    num_rows="dynamic" if not filtre_aktif_mi else "fixed",
                    use_container_width=True,
                    hide_index=True,
                    height=540,
                    column_config={
                        "firma_adi": st.column_config.TextColumn("Firma Adı"),
                        "telefon": st.column_config.TextColumn("Telefon"),
                        "portal_sifre": st.column_config.TextColumn("🔑 Katalog Şifresi"),
                        "portal_durum": st.column_config.SelectboxColumn("Erişim", options=["Aktif", "Pasif", ""], default="Aktif"),
                        "izinli_kaliteler": st.column_config.TextColumn("🧵 İzinli Kaliteler (Boş = Tümü)"),
                        "adres": st.column_config.TextColumn("Sevk Adresi"),
                        "ilce": st.column_config.TextColumn("İlçe"),
                        "il": st.column_config.TextColumn("İl"),
                        "eposta": st.column_config.TextColumn("E-posta"),
                        "vergi_dairesi": st.column_config.TextColumn("Vergi Dairesi"),
                        "vergi_no": st.column_config.TextColumn("Vergi No"),
                        "not": st.column_config.TextColumn("Not"),
                    },
                    key=f"musteri_editor_tablo_{musteri_erisim_f}_{musteri_arama.strip()}"
                )
                if st.button("💾 Müşteri Tablosu Değişikliklerini Kaydet (Alfabetik Sırayla)", type="primary", use_container_width=True, key="btn_musteri_guncelle"):
                    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
                    diger_mus = mus_tam_df[~mus_maske][MUSTERI_KOLONLARI].copy()
                    guncel_mus_parca = duz_m[MUSTERI_KOLONLARI].copy()
                    guncel_mus_parca = guncel_mus_parca[guncel_mus_parca["firma_adi"].notna() & (guncel_mus_parca["firma_adi"].astype(str).str.strip() != "")]
                    birlesik_mus = pd.concat([diger_mus, guncel_mus_parca], ignore_index=True)
                    birlesik_mus = birlesik_mus.sort_values(
                        by="firma_adi",
                        key=lambda s: s.map(_tr_alfabetik_anahtar)
                    ).reset_index(drop=True)
                    satirlar = [MUSTERI_KOLONLARI] + [[metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI] for _, r in birlesik_mus.iterrows()]
                    ws_musteriler.clear()
                    ws_musteriler.update("A1", satirlar, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = "✅ Müşteri bilgileri alfabetik sırayla güncellendi!"
                    st.rerun()

            elif secili_mus_alt == "kalite_yetki":
                st.markdown("#### 🧵 Müşteriye Özel Portal Stok Filtresi")
                st.caption("Seçtiğiniz müşterinin online katalogda hangi kumaş kalitelerini görebileceğini belirleyin. Hiç kalite seçilmezse müşteri **tüm stokları** görür.")

                if df_musteriler.empty:
                    st.info("Kayıtlı müşteri bulunamadı.")
                else:
                    mus_sirali = df_musteriler.copy()
                    for col in MUSTERI_KOLONLARI:
                        if col not in mus_sirali.columns:
                            mus_sirali[col] = ""
                        mus_sirali[col] = mus_sirali[col].fillna("").astype(str).str.strip()

                    mus_sirali = mus_sirali[mus_sirali["firma_adi"] != ""].sort_values(
                        by="firma_adi",
                        key=lambda s: s.map(_tr_alfabetik_anahtar)
                    ).reset_index(drop=True)

                    firma_listesi = mus_sirali["firma_adi"].tolist()
                    secilen_firma = st.selectbox(
                        "Müşteri / Firma Seçin",
                        firma_listesi,
                        index=None,
                        placeholder="Müşteri adını yazarak arayın veya seçin...",
                        key="kalite_yetki_firma_sec",
                    )

                    if secilen_firma:
                        secili_row = mus_sirali[mus_sirali["firma_adi"] == secilen_firma].iloc[0]
                        mevcut_izin_str = str(secili_row.get("izinli_kaliteler", "")).strip()
                        mevcut_parcalar = [p.strip() for p in mevcut_izin_str.split(",") if p.strip()]

                        norm_to_gercek = {tr_kucuk(k): k for k in tum_kalite_adlari}
                        varsayilan_secimler = []
                        secenek_havuzu = list(tum_kalite_adlari)
                        for p in mevcut_parcalar:
                            gercek = norm_to_gercek.get(tr_kucuk(p), p)
                            if gercek not in secenek_havuzu:
                                secenek_havuzu.append(gercek)
                            if gercek not in varsayilan_secimler:
                                varsayilan_secimler.append(gercek)

                        secilen_kaliteler = st.multiselect(
                            f"**{secilen_firma}** için görünür kumaş kaliteleri (Boş bırakılırsa TÜM stokları görür)",
                            options=secenek_havuzu,
                            default=varsayilan_secimler,
                            placeholder="Tüm kaliteler açık (kısıtlamak için kalite seçin)...",
                            key=f"ms_izinli_kaliteler_{secilen_firma}",
                        )

                        if secilen_kaliteler:
                            st.info(f"🔒 Bu müşteri portalda yalnızca şu **{len(secilen_kaliteler)}** kaliteyi görecek: **{', '.join(secilen_kaliteler)}**")
                        else:
                            st.success("🌐 Kısıtlama yok — bu müşteri portalda **tüm kumaş kalitelerini** görebilir.")

                        if st.button("💾 Müşteri Kalite Yetkisini Kaydet", type="primary", use_container_width=True, key="btn_kaydet_kalite_yetki"):
                            kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
                            yeni_izin_degeri = ", ".join(secilen_kaliteler)
                            mus_sirali.loc[mus_sirali["firma_adi"] == secilen_firma, "izinli_kaliteler"] = yeni_izin_degeri
                            satirlar = [MUSTERI_KOLONLARI] + [
                                [metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI]
                                for _, r in mus_sirali.iterrows()
                            ]
                            ws_musteriler.clear()
                            ws_musteriler.update("A1", satirlar, value_input_option="USER_ENTERED")
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"✅ '{secilen_firma}' için portal kalite ayarları kaydedildi!"
                            st.rerun()

            else:
                st.markdown("**➕ Tekli Müşteri & Katalog Şifresi Ekle**")
                tc1, tc2 = st.columns(2)
                with tc1:
                    tek_firma = st.text_input("Müşteri / Firma Adı", key="tek_firma")
                    tek_sifre = st.text_input("🔑 Katalog Şifresi", placeholder="Örn: 2540", key="tek_portal_sifre")
                    tek_eposta = st.text_input("E-posta", key="tek_eposta")
                    tek_il = st.text_input("İl", key="tek_il")
                    tek_vd = st.text_input("Vergi Dairesi", key="tek_vd")
                with tc2:
                    tek_tel = st.text_input("WhatsApp Telefon No", key="tek_tel")
                    tek_durum = st.selectbox("Katalog Erişimi", ["Aktif", "Pasif"], key="tek_portal_durum")
                    tek_adres = st.text_input("Adres", key="tek_adres")
                    tek_ilce = st.text_input("İlçe", key="tek_ilce")
                    tek_vn = st.text_input("Vergi Numarası", key="tek_vn")

                tek_izinli_kaliteler = st.multiselect(
                    "🧵 Portalda Görebileceği Kumaş Kaliteleri (Boş bırakılırsa tüm stokları görür)",
                    options=tum_kalite_adlari,
                    default=[],
                    placeholder="Tüm kaliteler görünür...",
                    key="tek_izinli_kaliteler",
                )

                if st.button("Müşteriyi Kaydet", type="primary", key="btn_tek_musteri", use_container_width=True):
                    if not tek_firma.strip():
                        st.error("Müşteri adı boş olamaz.")
                    else:
                        kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
                        ws_musteriler.append_row([
                            tek_firma.strip(),
                            tek_tel.strip(),
                            tek_eposta.strip(),
                            tek_adres.strip(),
                            tek_il.strip(),
                            tek_ilce.strip(),
                            tek_vd.strip(),
                            tek_vn.strip(),
                            tek_sifre.strip(),
                            tek_durum,
                            ", ".join(tek_izinli_kaliteler),
                            "",
                        ], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ {tek_firma.strip()} eklendi!"
                        st.rerun()

                st.markdown("---")
                st.markdown("**📥 Excel Şablonundan Toplu Müşteri Yükle**")
                musteri_dosya = st.file_uploader("Müşteri Excel / CSV dosyasını seçin", type=["xlsx", "xls", "csv"], key="musteri_excel_uploader")
                if st.button("📥 Excel'den Müşterileri İçeri Al", use_container_width=True):
                    if musteri_dosya is None:
                        st.warning("Lütfen önce bir Excel veya CSV dosyası seçin.")
                    else:
                        try:
                            yuklenen_df = pd.read_csv(musteri_dosya, dtype=str, header=None) if musteri_dosya.name.endswith(".csv") else pd.read_excel(musteri_dosya, dtype=str, header=None)
                            ayristirilanlar = musteri_excel_ayristir(yuklenen_df)
                            if not ayristirilanlar:
                                st.warning("Geçerli müşteri satırı bulunamadı.")
                            else:
                                mevcut_sozluk = {metin_hucre_temizle(r.get("firma_adi", "")): {k: metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI} for _, r in df_musteriler.iterrows() if metin_hucre_temizle(r.get("firma_adi", ""))}
                                yeni_s, gunc_s = 0, 0
                                for kayit in ayristirilanlar:
                                    f_ad = kayit["firma_adi"]
                                    if f_ad in mevcut_sozluk:
                                        for k in MUSTERI_KOLONLARI:
                                            if k not in ("firma_adi", "portal_sifre", "izinli_kaliteler") and kayit.get(k):
                                                mevcut_sozluk[f_ad][k] = kayit[k]
                                        gunc_s += 1
                                    else:
                                        mevcut_sozluk[f_ad] = kayit
                                        yeni_s += 1
                                ws_musteriler.clear()
                                ws_musteriler.update("A1", [MUSTERI_KOLONLARI] + [[v.get(k, "") for k in MUSTERI_KOLONLARI] for v in mevcut_sozluk.values()], value_input_option="USER_ENTERED")
                                onbellegi_temizle()
                                st.session_state["basari_mesaji"] = f"✅ {yeni_s} yeni müşteri eklendi, {gunc_s} güncellendi!"
                                st.rerun()
                        except Exception as e:
                            st.error(f"Hata: {e}")
        else:
            st.info("🔒 Toplu müşteri tablosu düzenleme yetkisi Admin hesabındadır.")
            musteri_arama_pers = st.text_input("🔍 Müşteri Ara (Firma adı, telefon, adres, il, ilçe)", placeholder="Örn: İpekyol, Merter, 0532...", key="musteri_havuzu_arama_pers")
            if not df_musteriler.empty:
                pers_kolonlar = ["firma_adi", "telefon", "adres", "ilce", "il"]
                pers_df = df_musteriler[pers_kolonlar].copy()
                for col in pers_kolonlar:
                    pers_df[col] = pers_df[col].fillna("").astype(str)
                sirali_pers, p_maske = musteri_filtrele(pers_df, musteri_arama_pers)
                st.caption("↕️ Sıralamak için sütun başlıklarına dokunun.")
                st.dataframe(sirali_pers[p_maske].reset_index(drop=True), use_container_width=True, hide_index=True, height=560)

    # 4. SEKME: ADMIN KULLANICI & YETKİ YÖNETİMİ
    elif secili_alt_sekme == "yetki" and admin_mi:
        st.subheader("🔐 Kullanıcı & Yetki Yönetimi (Admin Paneli)")
        kul_alt_kodlar = ["liste", "ekle"]
        kul_alt_etiketler = {
            "liste": "👥 Kayıtlı Kullanıcılar",
            "ekle": "➕ Yeni Kullanıcı Ekle",
        }
        if "yetki_panel_alt_sekme" not in st.session_state or st.session_state["yetki_panel_alt_sekme"] not in kul_alt_kodlar:
            st.session_state["yetki_panel_alt_sekme"] = "liste"

        secili_kul_alt = st.radio(
            "Kullanıcı Panel Alt Sekmesi",
            options=kul_alt_kodlar,
            format_func=lambda k: kul_alt_etiketler[k],
            horizontal=True,
            label_visibility="collapsed",
            key="yetki_panel_alt_sekme",
        )

        if secili_kul_alt == "liste":
            kul_tablo_df = df_kullanicilar[KULLANICI_KOLONLARI].copy()
            for col in KULLANICI_KOLONLARI:
                kul_tablo_df[col] = kul_tablo_df[col].fillna("").astype(str)
            kul_tablo_df = kul_tablo_df.sort_values(
                by="kullanici_adi",
                key=lambda s: s.map(_tr_alfabetik_anahtar)
            ).reset_index(drop=True)
            duz_kul = st.data_editor(
                kul_tablo_df,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                column_config={
                    "kullanici_adi": st.column_config.TextColumn("Kullanıcı Adı"),
                    "sifre": st.column_config.TextColumn("Şifre"),
                    "rol": st.column_config.SelectboxColumn("Rol", options=["Admin", "Personel"], default="Personel"),
                    "durum": st.column_config.SelectboxColumn("Durum", options=["Aktif", "Pasif"], default="Aktif"),
                },
                key="kullanici_editor_tablo"
            )
            if st.button("💾 Kullanıcı Değişikliklerini Kaydet", type="primary", use_container_width=True, key="btn_kul_guncelle"):
                temiz_k = duz_kul[duz_kul["kullanici_adi"].notna() & (duz_kul["kullanici_adi"].astype(str).str.strip() != "")]
                aktif_admin_var = any(
                    (str(r.get("rol", "")).strip() == "Admin") and (str(r.get("durum", "Aktif")).strip() != "Pasif")
                    for _, r in temiz_k.iterrows()
                )
                if not aktif_admin_var:
                    st.error("❌ Sistemde en az 1 aktif Admin kalmalıdır!")
                else:
                    satirlar = [KULLANICI_KOLONLARI] + [
                        [
                            metin_hucre_temizle(r.get("kullanici_adi", "")),
                            metin_hucre_temizle(r.get("sifre", "")),
                            metin_hucre_temizle(r.get("rol", "Personel")) or "Personel",
                            metin_hucre_temizle(r.get("durum", "Aktif")) or "Aktif",
                        ]
                        for _, r in temiz_k.iterrows()
                    ]
                    ws_kullanicilar.clear()
                    ws_kullanicilar.update("A1", satirlar, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = "✅ Kullanıcı ve yetki ayarları güncellendi!"
                    st.rerun()

        elif secili_kul_alt == "ekle":
            yeni_kul_ad = st.text_input("Kullanıcı Adı (Örn: Ahmet, Depo1)", key="yeni_kul_ad")
            yeni_kul_sifre = st.text_input("Şifre", key="yeni_kul_sifre")
            yeni_kul_rol = st.selectbox("Rol / Yetki", ["Personel", "Admin"], key="yeni_kul_rol")
            if st.button("➕ Kullanıcıyı Oluştur", type="primary", use_container_width=True, key="btn_yeni_kul_ekle"):
                ad_temiz = yeni_kul_ad.strip()
                sifre_temiz = yeni_kul_sifre.strip()
                if not ad_temiz or not sifre_temiz:
                    st.error("Kullanıcı adı ve şifre boş bırakılamaz.")
                else:
                    mevcut_kul_adlari = [tr_kucuk(x.strip()) for x in df_kullanicilar["kullanici_adi"].astype(str).tolist()]
                    if tr_kucuk(ad_temiz) in mevcut_kul_adlari:
                        st.error("Bu kullanıcı adı zaten kayıtlı!")
                    else:
                        kolonlari_tamamla(ws_kullanicilar, KULLANICI_KOLONLARI)
                        ws_kullanicilar.append_row([ad_temiz, sifre_temiz, yeni_kul_rol, "Aktif"], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ '{ad_temiz}' ({yeni_kul_rol}) kullanıcısı oluşturuldu!"
                        st.rerun()
