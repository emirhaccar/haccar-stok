import re
import streamlit as st
import pandas as pd
from datetime import datetime

from config_db import (
    ws_toplar,
    ws_kartela,
    ws_sevkiyat,
    TOPLAR_KOLONLARI,
    KARTELA_KOLONLARI,
    SEVKİYAT_KOLONLARI,
    toplar_baslik_kontrol,
    kolonlari_tamamla,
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
)

_TR_ALFABE = "0123456789abcçdefgğhıijklmnoöprsştuüvyzqwx"
_TR_SIRA_MAP = {ch: idx for idx, ch in enumerate(_TR_ALFABE)}


def _tr_alfabetik_anahtar(metin):
    s = tr_kucuk(str(metin or "").strip())
    return tuple(_TR_SIRA_MAP.get(ch, 100 + ord(ch)) for ch in s)


def _metin_norm(metin):
    return tr_kucuk(" ".join(str(metin or "").strip().split()))


def _yeni_renk_ayristir(girilen_metin):
    temiz = " ".join(str(girilen_metin or "").strip().split())
    if not temiz:
        return "", ""
    if " | " in temiz:
        parcalar = temiz.split(" | ", 1)
        return parcalar[0].strip(), parcalar[1].strip()
    if " - " in temiz:
        parcalar = temiz.split(" - ", 1)
        return parcalar[0].strip(), parcalar[1].strip()
    parcalar = temiz.split(" ", 1)
    if len(parcalar) == 2:
        return parcalar[0].strip(), parcalar[1].strip()
    return temiz, ""


def _hizli_metre_ayristir(metin):
    if not metin or not str(metin).strip():
        return []
    parcalar = re.split(r"[\n,;]+", str(metin).strip())
    sonuclar = []
    for p in parcalar:
        p_temiz = p.strip()
        if not p_temiz:
            continue
        deger = sayi_temizle(p_temiz)
        if deger > 0:
            sonuclar.append(round(float(deger), 2))
    return sonuclar


def _kartela_yeni_kayit_ekle(df_kartela, kalite_ad, renk_no, renk_adi, aktif_kullanici):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    mevcut_degerler = ws_kartela.get_all_values()
    baslik = mevcut_degerler[0] if mevcut_degerler else list(KARTELA_KOLONLARI)
    for k in KARTELA_KOLONLARI:
        if k not in baslik:
            baslik.append(k)

    son_id = 0
    for r in mevcut_degerler[1:]:
        if r and str(r[0]).strip().isdigit():
            son_id = max(son_id, int(str(r[0]).strip()))

    yeni_satir_map = {
        "id": str(son_id + 1),
        "kalite_ad": str(kalite_ad).strip(),
        "renk_no": str(renk_no).strip(),
        "renk_adi": str(renk_adi).strip(),
        "gorsel_url": "",
        "ekleyen": str(aktif_kullanici).strip(),
        "ekleme_tarihi": simdi_damga(),
    }
    satir_listesi = [yeni_satir_map.get(kol, "") for kol in baslik]
    ws_kartela.append_row(satir_listesi, value_input_option="USER_ENTERED")


def _toplar_toplu_guncelle(guncelleme_haritasi):
    """
    guncelleme_haritasi: {
        "123": {
            "durum": "Hatalı" / "Depoda",
            "metre": 54.20 (opsiyonel),
            "kg": 16.10 (opsiyonel),
            "raf_no": "..." (opsiyonel),
            "not_ek": "[30.12 Hatalı Ayrıldı: ...]" (opsiyonel)
        }
    }
    """
    toplar_baslik_kontrol()
    tum_top_degerler = ws_toplar.get_all_values()
    t_baslik = tum_top_degerler[0]
    for k in TOPLAR_KOLONLARI:
        if k not in t_baslik:
            t_baslik.append(k)

    idx_id = t_baslik.index("id")
    idx_mt = t_baslik.index("metre")
    idx_kg = t_baslik.index("kg")
    idx_durum = t_baslik.index("durum")
    idx_raf = t_baslik.index("raf_no")
    idx_not = t_baslik.index("konum_notu")

    guncel_satirlar = [t_baslik]
    for r in tum_top_degerler[1:]:
        r_tam = r + [""] * (len(t_baslik) - len(r))
        top_id_str = str(r_tam[idx_id]).strip()
        if top_id_str in guncelleme_haritasi:
            deg = guncelleme_haritasi[top_id_str]
            if "durum" in deg and deg["durum"]:
                r_tam[idx_durum] = str(deg["durum"]).strip()
            if "metre" in deg and deg["metre"] is not None:
                r_tam[idx_mt] = tr_sayi_yaz(deg["metre"])
            if "kg" in deg and deg["kg"] is not None:
                r_tam[idx_kg] = tr_sayi_yaz(deg["kg"])
            if "raf_no" in deg and deg["raf_no"] is not None:
                r_tam[idx_raf] = metin_hucre_temizle(deg["raf_no"])
            if "not_ek" in deg and deg["not_ek"]:
                eski_not = str(r_tam[idx_not]).strip()
                r_tam[idx_not] = f"{eski_not} | {deg['not_ek']}".strip(" |")
        guncel_satirlar.append(r_tam[:len(t_baslik)])

    ws_toplar.clear()
    ws_toplar.update("A1", guncel_satirlar, value_input_option="USER_ENTERED")


def _sevkiyat_iade_notu_ekle(top_id_set, iade_not_metni):
    try:
        kolonlari_tamamla(ws_sevkiyat, SEVKİYAT_KOLONLARI)
        tum_svk = ws_sevkiyat.get_all_values()
        if len(tum_svk) <= 1:
            return
        s_baslik = tum_svk[0]
        if "top_id" not in s_baslik:
            return
        idx_top_id = s_baslik.index("top_id")
        idx_aciklama = s_baslik.index("aciklama") if "aciklama" in s_baslik else -1
        if idx_aciklama < 0:
            return

        degisti = False
        yeni_satirlar = [s_baslik]
        for r in tum_svk[1:]:
            r_tam = r + [""] * (len(s_baslik) - len(r))
            if str(r_tam[idx_top_id]).strip() in top_id_set:
                eski = str(r_tam[idx_aciklama]).strip()
                if iade_not_metni not in eski:
                    r_tam[idx_aciklama] = f"{eski} | {iade_not_metni}".strip(" |")
                    degisti = True
            yeni_satirlar.append(r_tam[:len(s_baslik)])

        if degisti:
            ws_sevkiyat.clear()
            ws_sevkiyat.update("A1", yeni_satirlar, value_input_option="USER_ENTERED")
    except Exception:
        pass


def render_stok_yonetimi(df_kartela, df_toplar, df_musteriler, df_katalog_giris, aktif_kullanici, admin_mi, df_sevkiyat=None):
    st.subheader("📦 Kalite Bazlı Top Listesi, Raf & Palet Yönetimi")

    # Yatay kayar sekme çubuğu görünümü (asla başa atmayan kilitli yapı)
    st.markdown("""
    <style>
        div[data-testid="stMainBlockContainer"] div[data-testid="stRadio"] > div[role="radiogroup"] {
            display: flex !important;
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            overflow-x: auto !important;
            -webkit-overflow-scrolling: touch !important;
            gap: 4px !important;
            border-bottom: 1px solid rgba(128, 128, 128, 0.25) !important;
            padding-bottom: 2px !important;
            margin-bottom: 14px !important;
            scrollbar-width: none !important;
        }
        div[data-testid="stMainBlockContainer"] div[data-testid="stRadio"] > div[role="radiogroup"]::-webkit-scrollbar {
            display: none !important;
        }
        div[data-testid="stMainBlockContainer"] div[data-testid="stRadio"] > div[role="radiogroup"] label {
            flex: 0 0 auto !important;
            white-space: nowrap !important;
            background: transparent !important;
            border: none !important;
            border-bottom: 2px solid transparent !important;
            border-radius: 0 !important;
            padding: 8px 14px !important;
            margin: 0 !important;
            cursor: pointer !important;
            font-size: 14px !important;
            font-weight: 500 !important;
            opacity: 0.72 !important;
        }
        div[data-testid="stMainBlockContainer"] div[data-testid="stRadio"] > div[role="radiogroup"] label > div:first-child {
            display: none !important;
        }
        div[data-testid="stMainBlockContainer"] div[data-testid="stRadio"] > div[role="radiogroup"] label:has(input:checked) {
            border-bottom: 2px solid #ff4b4b !important;
            color: #ff4b4b !important;
            font-weight: 600 !important;
            opacity: 1 !important;
        }
    </style>
    """, unsafe_allow_html=True)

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

    sekme_basliklari = [
        "📋 Depo Stok Listesi",
        "⚠️ Hatalı Havuz & İade",
        "➕ Manuel Yeni Top Ekle",
        "✂️ Numune / Fire Düşümü",
        "🖼️ Hazır Stok Görseli",
    ]
    if admin_mi:
        sekme_basliklari.append("🗑️ Toplu Top Sil")

    if "stok_secili_alt_sekme" not in st.session_state or st.session_state["stok_secili_alt_sekme"] not in sekme_basliklari:
        st.session_state["stok_secili_alt_sekme"] = sekme_basliklari[0]

    secili_sekme = st.radio(
        "Stok Alt Sekmeleri",
        options=sekme_basliklari,
        horizontal=True,
        label_visibility="collapsed",
        key="stok_secili_alt_sekme",
    )

    # -----------------------------------------------------------------------
    # 1. SEKME: DEPO STOK LİSTESİ
    # -----------------------------------------------------------------------
    if secili_sekme == "📋 Depo Stok Listesi":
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
            df_tam = df_tam.sort_values("id", ascending=False).reset_index(drop=True)

            fc1, fc2, fc3 = st.columns([1.4, 1.0, 1.4])
            with fc1:
                secili_kalite = st.selectbox("Kalite Filtrele", ["Tümü"] + sorted(df_tam["kalite_ad"].unique().tolist(), key=_tr_alfabetik_anahtar))
            with fc2:
                secili_durum = st.selectbox("Durum Filtrele", ["Depoda", "Hatalı", "Sevk Edildi", "Tümü"])
            with fc3:
                raf_palet_ara = st.text_input("🗄️ Raf / Palet / Barkod Ara", placeholder="Örn: A-12, Palet 2, barkod...", key="stok_raf_ara")

            maske = pd.Series(True, index=df_tam.index)
            if secili_kalite != "Tümü":
                maske &= (df_tam["kalite_ad"] == secili_kalite)
            if secili_durum != "Tümü":
                maske &= (df_tam["durum"] == secili_durum)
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

            st.caption("↕️ Sıralamak için tablo sütun başlıklarına dokunun.")
            duzenlenecek_kolonlar = [
                "kalite_ad", "renk_adi", "renk_no", "metre",
                "boyahane", "boyahane_kodu", "raf_no", "konum_notu",
                "kg", "barkod", "durum", "id", "ekleyen", "ekleme_tarihi"
            ]
            duzenlenen = st.data_editor(
                gorunen_df[duzenlenecek_kolonlar],
                num_rows="dynamic" if admin_mi else "fixed",
                use_container_width=True,
                hide_index=True,
                height=540,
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
                    "durum": st.column_config.SelectboxColumn("Durum", options=["Depoda", "Hatalı", "Sevk Edildi"], default="Depoda"),
                    "id": st.column_config.NumberColumn("Top ID", format="%d"),
                    "ekleyen": st.column_config.TextColumn("Giriş Yapan"),
                    "ekleme_tarihi": st.column_config.TextColumn("Giriş Zamanı"),
                },
                key=f"stok_editor_{secili_kalite}_{secili_durum}"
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

    # -----------------------------------------------------------------------
    # 2. SEKME: HATALI STOK HAVUZU & İADE İŞLEMLERİ
    # -----------------------------------------------------------------------
    elif secili_sekme == "⚠️ Hatalı Havuz & İade":
        st.markdown("#### ⚠️ Hatalı / Defolu Stok Havuzu & İade Yönetimi")
        st.caption(
            "Bu havuzdaki toplar sağlam satış stoğundan ve müşteri kataloğundan ayrı tutulur; yanlışlıkla normal sevkiyata eklenmez."
        )

        # Ortak zenginleştirilmiş tablo hazırla
        df_zengin = pd.DataFrame()
        if not df_toplar.empty:
            df_zengin = df_toplar.copy()
            df_zengin["id_int"] = pd.to_numeric(df_zengin["id"], errors="coerce").fillna(0).astype(int)
            df_zengin["renk_no"] = df_zengin["renk_no"].astype(str).str.strip()
            df_zengin["durum_temiz"] = df_zengin["durum"].astype(str).str.strip()
            df_zengin["metre_num"] = df_zengin["metre"].apply(sayi_temizle)
            df_zengin["kg_num"] = df_zengin["kg"].apply(sayi_temizle)
            df_zengin["barkod_temiz"] = df_zengin["barkod"].apply(barkod_temizle) if "barkod" in df_zengin.columns else ""
            df_zengin["raf_no"] = df_zengin["raf_no"].fillna("").astype(str) if "raf_no" in df_zengin.columns else ""
            df_zengin["konum_notu"] = df_zengin["konum_notu"].fillna("").astype(str) if "konum_notu" in df_zengin.columns else ""
            df_zengin["boyahane"] = df_zengin["boyahane"].fillna("").astype(str) if "boyahane" in df_zengin.columns else ""

            k_map_h = df_kartela.copy() if not df_kartela.empty else pd.DataFrame(columns=["renk_no", "kalite_ad", "renk_adi"])
            k_map_h["renk_no"] = k_map_h["renk_no"].astype(str).str.strip()
            df_zengin = df_zengin.merge(k_map_h[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
            df_zengin["kalite_ad"] = df_zengin["kalite_ad"].fillna("Tanımsız")
            df_zengin["renk_adi"] = df_zengin["renk_adi"].fillna("")

        hatali_df = (
            df_zengin[df_zengin["durum_temiz"] == "Hatalı"]
            .sort_values("id_int", ascending=False)
            .reset_index(drop=True)
            if not df_zengin.empty else pd.DataFrame()
        )

        # Üst özet metrikler
        hm1, hm2, hm3 = st.columns(3)
        hm1.metric("Hatalı Havuz Top Sayısı", f"{len(hatali_df)} Top")
        hm2.metric("Hatalı Havuz Toplam Metre", f"{float(hatali_df['metre_num'].sum()) if not hatali_df.empty else 0.0:.2f} mt")
        hm3.metric("Hatalı Havuz Toplam Kilo", f"{float(hatali_df['kg_num'].sum()) if not hatali_df.empty else 0.0:.2f} kg")

        st.markdown("---")

        # --- BÖLÜM A: MÜŞTERİDEN İADE GELEN TOPU SİSTEME İŞLEME ---
        with st.expander("↩️ Müşteriden İade Gelen Topu Geri Al (Sağlam Stoğa veya Hatalı Havuzuna)", expanded=True):
            sevk_edilmis_df = (
                df_zengin[df_zengin["durum_temiz"] == "Sevk Edildi"]
                .sort_values("id_int", ascending=False)
                .reset_index(drop=True)
                if not df_zengin.empty else pd.DataFrame()
            )

            if sevk_edilmis_df.empty:
                st.info("Sistemde şu an 'Sevk Edildi' durumunda kayıtlı top bulunmuyor. Yeni bir iade topu ise '➕ Manuel Yeni Top Ekle' sekmesinden doğrudan Hatalı Havuzuna veya Depoya girebilirsiniz.")
            else:
                # Sevkiyat tablosundan müşteri ve fiş eşleşmesi bul
                son_svk_map = {}
                if df_sevkiyat is not None and not df_sevkiyat.empty and "top_id" in df_sevkiyat.columns:
                    svk_tmp = df_sevkiyat.copy()
                    svk_tmp["top_id_str"] = svk_tmp["top_id"].astype(str).str.strip()
                    for _, sr in svk_tmp.iterrows():
                        tid = sr["top_id_str"]
                        firma_s = str(sr.get("firma_adi", "")).strip()
                        fis_s = str(sr.get("fis_no", "")).strip()
                        tarih_s = str(sr.get("tarih", "")).strip()
                        son_svk_map[tid] = f"{firma_s} (Fiş: {fis_s} - {tarih_s})".strip()

                iade_etiketler = []
                iade_row_map = {}
                for _, r in sevk_edilmis_df.iterrows():
                    tid_s = str(int(r["id_int"]))
                    svk_bilgi = son_svk_map.get(tid_s, "Sevk Kaydı")
                    bk_ek = f" [Barkod: {r['barkod_temiz']}]" if r["barkod_temiz"] else ""
                    etk = (
                        f"Top #{tid_s} | {r['kalite_ad']} — {r['renk_no']} {r['renk_adi']} | "
                        f"{r['metre_num']:.2f} mt{bk_ek} → {svk_bilgi}"
                    )
                    iade_etiketler.append(etk)
                    iade_row_map[etk] = (r, svk_bilgi)

                secilen_iade_etiket = st.selectbox(
                    "İade Gelen Topu Seçin (Barkod, Müşteri, Fiş No veya Top No yazarak arayın)",
                    options=iade_etiketler,
                    index=None,
                    placeholder="Örn: 0001136794, Emir Haccar, #145...",
                    key="iade_top_secim_kutusu",
                )

                if secilen_iade_etiket:
                    i_row, i_svk_bilgi = iade_row_map[secilen_iade_etiket]
                    ic1, ic2, ic3 = st.columns([1.4, 1.0, 1.2])
                    with ic1:
                        iade_hedef_durum = st.radio(
                            "İade Gelen Top Nereye Alınsın?",
                            options=[
                                "⚠️ Hatalı / Defolu Havuzuna Ayır",
                                "✅ Sağlam — 1. Kalite Depo Stoğuna Geri Al",
                            ],
                            key="iade_hedef_secim",
                        )
                    with ic2:
                        donen_mt = st.number_input(
                            f"Dönen Metre (Giden: {i_row['metre_num']:.2f} mt)",
                            min_value=0.10,
                            max_value=max(500.0, float(i_row["metre_num"]) * 1.5),
                            value=float(i_row["metre_num"]) if i_row["metre_num"] > 0 else 1.0,
                            step=0.10,
                            format="%.2f",
                            key="iade_donen_mt",
                        )
                    with ic3:
                        iade_raf = st.text_input(
                            "🗄️ Yeni Raf / Hatalı Bölge",
                            value=i_row["raf_no"],
                            placeholder="Örn: Hatalı-1, Defo Köşesi...",
                            key="iade_raf_input",
                        )

                    iade_sebep = st.text_input(
                        "İade Nedeni / Açıklama *",
                        placeholder="Örn: Boya ton farkı, Dokuma hatası, Müşteri renk vazgeçti...",
                        key="iade_sebep_input",
                    )

                    if st.button("↩️ İadeyi Onayla ve Sisteme İşle", type="primary", use_container_width=True, key="btn_iade_isle"):
                        hedef_durum_kod = "Hatalı" if iade_hedef_durum.startswith("⚠️") else "Depoda"
                        eski_mt = float(i_row["metre_num"])
                        eski_kg = float(i_row["kg_num"])
                        yeni_kg = round(eski_kg * (donen_mt / eski_mt), 2) if eski_mt > 0 else eski_kg

                        tarih_kisa = datetime.now().strftime("%d.%m.%Y")
                        sebep_temiz = iade_sebep.strip() or ("Kusurlu İade" if hedef_durum_kod == "Hatalı" else "Sağlam İade")
                        not_metni = f"[{tarih_kisa} İADE ({hedef_durum_kod}): {sebep_temiz} | {donen_mt:.2f} mt - {aktif_kullanici}]"
                        tid_hedef = str(int(i_row["id_int"]))

                        with st.spinner("İade top stoğa işleniyor..."):
                            _toplar_toplu_guncelle({
                                tid_hedef: {
                                    "durum": hedef_durum_kod,
                                    "metre": round(float(donen_mt), 2),
                                    "kg": yeni_kg,
                                    "raf_no": iade_raf.strip(),
                                    "not_ek": not_metni,
                                }
                            })
                            _sevkiyat_iade_notu_ekle(
                                {tid_hedef},
                                f"[İADE ALINDI {tarih_kisa} -> {hedef_durum_kod}: {sebep_temiz}]",
                            )

                        onbellegi_temizle()
                        hedef_etiket = "⚠️ Hatalı Stok Havuzuna" if hedef_durum_kod == "Hatalı" else "✅ 1. Kalite Depo Stoğuna"
                        st.session_state["basari_mesaji"] = (
                            f"↩️ Top #{tid_hedef} ({donen_mt:.2f} mt) **{i_svk_bilgi}** kaydından iade alınarak **{hedef_etiket}** aktarıldı!"
                        )
                        st.rerun()

        # --- BÖLÜM B: DEPODAKİ / PARTİDEKİ SAĞLAM TOPU HATALI HAVUZUNA AYIRMA ---
        with st.expander("🚫 Depodaki / Partideki Topu Hatalı Havuzuna Ayır", expanded=False):
            if depoda_hazir_df.empty:
                st.info("Depoda şu an sağlam durumda ayrılacak top bulunmuyor.")
            else:
                st.caption("Parti içinden defolu çıkan veya kalite kontrolde hatalı tespit edilen topları seçip tek seferde Hatalı Havuzuna alabilirsiniz.")
                secilen_hatali_ayir = st.multiselect(
                    "Hatalı Havuzuna Ayrılacak Topları Seçin",
                    options=depoda_hazir_df["etiket"].tolist(),
                    placeholder="Barkod, kalite, renk veya top no yazarak seçin...",
                    key="depodan_hataliya_secim",
                )
                ha_c1, ha_c2 = st.columns([2, 1])
                with ha_c1:
                    hata_sebebi_giris = st.text_input(
                        "Hata / Kusur Açıklaması *",
                        placeholder="Örn: Çözgü izi, Boyahane lekesi, Kenar yırtığı, Parti 42 defo...",
                        key="depodan_hatali_sebep",
                    )
                with ha_c2:
                    hatali_bolge_raf = st.text_input(
                        "🗄️ Hatalı Raf / Köşe (Opsiyonel)",
                        placeholder="Örn: Hatalı Alan-A",
                        key="depodan_hatali_raf",
                    )

                if secilen_hatali_ayir:
                    sec_h_df = depoda_hazir_df[depoda_hazir_df["etiket"].isin(secilen_hatali_ayir)]
                    st.warning(
                        f"⚠️ Seçili **{len(sec_h_df)} top** ({float(sec_h_df['metre_num'].sum()):.2f} mt) "
                        f"normal satış stoğundan çıkarılıp **Hatalı Havuzu**na alınacak."
                    )

                if st.button("🚫 Seçili Topları Hatalı Havuzuna Aktar", type="primary", use_container_width=True, key="btn_hatali_havuzuna_aktar"):
                    if not secilen_hatali_ayir:
                        st.error("⚠️ Lütfen en az 1 top seçin.")
                    else:
                        sec_h_df = depoda_hazir_df[depoda_hazir_df["etiket"].isin(secilen_hatali_ayir)]
                        tarih_kisa = datetime.now().strftime("%d.%m.%Y")
                        sebep_txt = hata_sebebi_giris.strip() or "Kalite kontrol hatalı ayrım"
                        guncelleme_map = {}
                        for _, r in sec_h_df.iterrows():
                            tid_s = str(int(r["id_int"]))
                            guncelleme_map[tid_s] = {
                                "durum": "Hatalı",
                                "raf_no": hatali_bolge_raf.strip() if hatali_bolge_raf.strip() else None,
                                "not_ek": f"[{tarih_kisa} HATALI AYRILDI: {sebep_txt} - {aktif_kullanici}]",
                            }

                        with st.spinner("Toplar Hatalı Havuzuna aktarılıyor..."):
                            _toplar_toplu_guncelle(guncelleme_map)

                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = (
                            f"🚫 **{len(sec_h_df)} top** ({float(sec_h_df['metre_num'].sum()):.2f} mt) **Hatalı Havuzu**na aktarıldı!"
                        )
                        st.rerun()

        # --- BÖLÜM C: HATALI STOK HAVUZU LİSTESİ & SAĞLAM STOĞA GERİ ALMA ---
        st.markdown("#### 📋 Hatalı Stok Havuzu Listesi")
        if hatali_df.empty:
            st.success("✅ Hatalı stok havuzunda şu an hiç top bulunmuyor.")
        else:
            # Kalite bazlı özet
            ozet_h = (
                hatali_df.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False)
                .agg(Top=("id_int", "count"), Metre=("metre_num", "sum"), Kg=("kg_num", "sum"))
                .sort_values(["kalite_ad", "Metre"], ascending=[True, False])
            )
            with st.expander("📊 Kalite & Renk Bazlı Hatalı Stok Özeti", expanded=False):
                st.dataframe(
                    ozet_h.rename(columns={
                        "kalite_ad": "Kalite Adı",
                        "renk_no": "Renk No",
                        "renk_adi": "Renk Adı",
                        "Metre": "Toplam Metre (mt)",
                        "Kg": "Toplam Kilo (kg)",
                    }),
                    use_container_width=True,
                    hide_index=True,
                )

            gosterim_h = hatali_df[[
                "id_int", "kalite_ad", "renk_no", "renk_adi",
                "metre_num", "kg_num", "barkod_temiz", "boyahane", "raf_no", "konum_notu"
            ]].rename(columns={
                "id_int": "Top ID",
                "kalite_ad": "Kalite Adı",
                "renk_no": "Renk No",
                "renk_adi": "Renk Adı",
                "metre_num": "Metre (mt)",
                "kg_num": "Kilo (kg)",
                "barkod_temiz": "Barkod",
                "boyahane": "Boyahane",
                "raf_no": "Raf / Bölge",
                "konum_notu": "Hata / İade Geçmişi",
            })
            st.dataframe(gosterim_h, use_container_width=True, hide_index=True, height=360)

            # Hatalı havuzundan sağlam stoğa geri döndürme (tamir / yanlış ayrım düzeltme)
            st.markdown("**♻️ Hatalı Havuzundan Sağlam Stoğa Geri Al (Tamir / Düzeltme)**")
            hatali_df["h_etiket"] = [
                f"Top #{r_id} | {k_ad} — {r_no} {r_ad}".strip() + f" | {mt:.2f} mt" + (f" [Barkod: {bk}]" if bk else "")
                for r_id, k_ad, r_no, r_ad, mt, bk in zip(
                    hatali_df["id_int"], hatali_df["kalite_ad"], hatali_df["renk_no"],
                    hatali_df["renk_adi"], hatali_df["metre_num"], hatali_df["barkod_temiz"]
                )
            ]
            geri_secilenler = st.multiselect(
                "Tekrar 1. Kalite Satış Stoğuna ('Depoda') Alınacak Topları Seçin",
                options=hatali_df["h_etiket"].tolist(),
                key="hatali_geri_al_secim",
            )
            if geri_secilenler:
                if st.button("✅ Seçili Topları Sağlam Stoğa ('Depoda') Geri Döndür", type="primary", use_container_width=True, key="btn_hatali_geri_al"):
                    geri_df = hatali_df[hatali_df["h_etiket"].isin(geri_secilenler)]
                    tarih_kisa = datetime.now().strftime("%d.%m.%Y")
                    g_map = {
                        str(int(r["id_int"])): {
                            "durum": "Depoda",
                            "not_ek": f"[{tarih_kisa} SAĞLAM STOĞA GERİ ALINDI - {aktif_kullanici}]",
                        }
                        for _, r in geri_df.iterrows()
                    }
                    with st.spinner("Toplar sağlam stoğa geri alınıyor..."):
                        _toplar_toplu_guncelle(g_map)
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = (
                        f"✅ **{len(geri_df)} top** ({float(geri_df['metre_num'].sum()):.2f} mt) tekrar 1. kalite satış stoğuna alındı!"
                    )
                    st.rerun()

    # -----------------------------------------------------------------------
    # 3. SEKME: MANUEL YENİ TOP EKLE
    # -----------------------------------------------------------------------
    elif secili_sekme == "➕ Manuel Yeni Top Ekle":
        st.markdown("#### ➕ Manuel Yeni Top Ekle")
        if "manuel_k_sayac" not in st.session_state:
            st.session_state["manuel_k_sayac"] = 0

        sayac_m = st.session_state["manuel_k_sayac"]

        k_df_hazir = df_kartela.copy() if not df_kartela.empty else pd.DataFrame(columns=["kalite_ad", "renk_no", "renk_adi"])
        if not k_df_hazir.empty:
            k_df_hazir["kalite_ad"] = k_df_hazir["kalite_ad"].fillna("").astype(str).str.strip()
            k_df_hazir["renk_no"] = k_df_hazir["renk_no"].fillna("").astype(str).str.strip()
            k_df_hazir["renk_adi"] = k_df_hazir["renk_adi"].fillna("").astype(str).str.strip()
            k_df_hazir["kalite_norm"] = k_df_hazir["kalite_ad"].apply(_metin_norm)

        mevcut_kaliteler = sorted(
            [k for k in k_df_hazir["kalite_ad"].unique().tolist() if k] if not k_df_hazir.empty else [],
            key=_tr_alfabetik_anahtar,
        )
        mevcut_kalite_norm_map = {_metin_norm(k): k for k in mevcut_kaliteler}

        kr_c1, kr_c2 = st.columns(2)
        with kr_c1:
            secilen_kalite_ham = st.selectbox(
                "1. Kumaş Kalitesi *",
                options=mevcut_kaliteler,
                index=None,
                accept_new_options=True,
                placeholder="Kalite seçin veya yeni kalite adı yazın...",
                key=f"manuel_kalite_kutusu_{sayac_m}",
            )

        yeni_kalite_mi = False
        kesin_kalite_adi = ""
        if secilen_kalite_ham and str(secilen_kalite_ham).strip():
            ham_k_temiz = " ".join(str(secilen_kalite_ham).strip().split())
            norm_k = _metin_norm(ham_k_temiz)
            if norm_k in mevcut_kalite_norm_map:
                kesin_kalite_adi = mevcut_kalite_norm_map[norm_k]
            else:
                kesin_kalite_adi = ham_k_temiz
                yeni_kalite_mi = True

        kalite_renk_secenekleri = []
        mevcut_renk_etiket_map = {}
        if kesin_kalite_adi and not yeni_kalite_mi and not k_df_hazir.empty:
            alt_renk_df = k_df_hazir[
                (k_df_hazir["kalite_norm"] == _metin_norm(kesin_kalite_adi))
                & (~k_df_hazir["renk_no"].str.startswith("KRT-"))
                & (k_df_hazir["renk_no"] != "")
            ].copy()
            alt_renk_df["_sira"] = alt_renk_df["renk_no"].map(_tr_alfabetik_anahtar)
            alt_renk_df = alt_renk_df.sort_values("_sira")
            for _, rr in alt_renk_df.iterrows():
                r_no = rr["renk_no"]
                r_ad = rr["renk_adi"]
                etiket = f"{r_no} | {r_ad}" if r_ad else r_no
                if etiket not in mevcut_renk_etiket_map:
                    kalite_renk_secenekleri.append(etiket)
                    mevcut_renk_etiket_map[etiket] = (r_no, r_ad)

        with kr_c2:
            secilen_renk_ham = st.selectbox(
                "2. Renk No / Renk Adı *",
                options=kalite_renk_secenekleri,
                index=None,
                accept_new_options=True,
                placeholder="Renk seçin veya yeni yazın (Örn: 8895 Siyah)...",
                key=f"manuel_renk_kutusu_{sayac_m}_{_metin_norm(kesin_kalite_adi)}",
            )

        yeni_renk_mi = False
        kesin_renk_no = ""
        kesin_renk_adi = ""
        if secilen_renk_ham and str(secilen_renk_ham).strip():
            ham_r_temiz = str(secilen_renk_ham).strip()
            if ham_r_temiz in mevcut_renk_etiket_map:
                kesin_renk_no, kesin_renk_adi = mevcut_renk_etiket_map[ham_r_temiz]
            else:
                kesin_renk_no, kesin_renk_adi = _yeni_renk_ayristir(ham_r_temiz)
                if not k_df_hazir.empty and kesin_renk_no:
                    eslesen_r = k_df_hazir[
                        (k_df_hazir["kalite_norm"] == _metin_norm(kesin_kalite_adi))
                        & (k_df_hazir["renk_no"].apply(_metin_norm) == _metin_norm(kesin_renk_no))
                    ]
                    if not eslesen_r.empty:
                        kesin_renk_no = str(eslesen_r.iloc[0]["renk_no"]).strip()
                        kesin_renk_adi = str(eslesen_r.iloc[0]["renk_adi"]).strip()
                    else:
                        yeni_renk_mi = True
                else:
                    yeni_renk_mi = True

        if yeni_kalite_mi or yeni_renk_mi:
            eklenecek_bilgiler = []
            if yeni_kalite_mi and kesin_kalite_adi:
                eklenecek_bilgiler.append(f"➕ **{kesin_kalite_adi}** yeni kalite olarak kartelaya eklenecek")
            if yeni_renk_mi and kesin_renk_no:
                renk_etiket_goster = f"{kesin_renk_no} ({kesin_renk_adi})" if kesin_renk_adi else kesin_renk_no
                eklenecek_bilgiler.append(f"➕ **{renk_etiket_goster}** yeni renk olarak kartelaya eklenecek")
            if eklenecek_bilgiler:
                st.info("  •  ".join(eklenecek_bilgiler))

        with st.form(key=f"form_manuel_top_ekle_{sayac_m}", clear_on_submit=False):
            mc_b1, mc_durum, mc_raf, mc_not = st.columns([1.1, 1.1, 0.9, 1.3])
            with mc_b1:
                m_boyahane = st.text_input("Boyahane / Kaynak", value="Manuel Giriş")
            with mc_durum:
                m_hedef_durum = st.selectbox("Stok Havuzu", ["Depoda", "Hatalı"])
            with mc_raf:
                m_raf = st.text_input("🗄️ Raf Numarası", placeholder="Örn: A-12, Hatalı-1...")
            with mc_not:
                m_konum_notu = st.text_input("🪵 Palet / Konum / Hata Notu", placeholder="Örn: Palet 2, Müşteri iadesi...")

            hizli_metre_metni = st.text_area(
                "Metre Girişi *",
                placeholder="1 top veya birden fazla top girebilirsiniz — Örn: 52.4 veya 52.4, 48.1, 55.0 (virgülle veya alt alta yazın)",
                height=90,
                key=f"manuel_hizli_metre_{sayac_m}",
            )

            with st.expander("📋 Kilo veya Barkod ile Satır Satır Girmek İçin Açın (Opsiyonel)"):
                baslangic_top_df = pd.DataFrame({
                    "Metre (mt) *": [0.0, 0.0, 0.0, 0.0, 0.0],
                    "Kilo (kg)": [0.0, 0.0, 0.0, 0.0, 0.0],
                    "Barkod No (Varsa)": ["", "", "", "", ""],
                })
                girilen_toplar_df = st.data_editor(
                    baslangic_top_df,
                    num_rows="dynamic",
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Metre (mt) *": st.column_config.NumberColumn("Metre (mt) *", min_value=0.0, step=0.5, format="%.2f"),
                        "Kilo (kg)": st.column_config.NumberColumn("Kilo (kg)", min_value=0.0, step=0.1, format="%.2f"),
                        "Barkod No (Varsa)": st.column_config.TextColumn("Barkod No (Varsa)", width="medium"),
                    },
                    key=f"manuel_coklu_editor_{sayac_m}",
                )

            manuel_mukerrer_onay = st.checkbox(
                "Aynı barkod sistemde varsa bile yeni top olarak ekle",
                value=False,
            )
            form_gonderildi = st.form_submit_button("✅ Stoğa Ekle", type="primary", use_container_width=True)

        if form_gonderildi:
            gecerli_toplar = []
            for h_mt in _hizli_metre_ayristir(hizli_metre_metni):
                gecerli_toplar.append((h_mt, 0.0, ""))
            for _, r in girilen_toplar_df.iterrows():
                mt_val = sayi_temizle(r.get("Metre (mt) *", 0))
                kg_val = sayi_temizle(r.get("Kilo (kg)", 0))
                bk_val = barkod_temizle(r.get("Barkod No (Varsa)", ""))
                if mt_val > 0:
                    gecerli_toplar.append((mt_val, kg_val, bk_val))

            mevcut_barkodlar_on = set(df_toplar["barkod"].apply(barkod_temizle).tolist()) if (not df_toplar.empty and "barkod" in df_toplar.columns) else set()
            cakisan_barkodlar = [bk for _, _, bk in gecerli_toplar if bk and bk in mevcut_barkodlar_on]

            if not kesin_kalite_adi:
                st.error("⚠️ Lütfen önce '1. Kumaş Kalitesi' kutusundan kalite seçin veya yeni kalite adını yazın!")
            elif not kesin_renk_no:
                st.error("⚠️ Lütfen '2. Renk No / Renk Adı' kutusundan renk seçin veya yeni renk yazın!")
            elif not gecerli_toplar:
                st.error("⚠️ En az 1 top için 0'dan büyük bir Metre değeri girmelisiniz.")
            elif cakisan_barkodlar and not manuel_mukerrer_onay:
                st.warning(f"⚠️ **{', '.join(cakisan_barkodlar)}** barkodları sistemde zaten kayıtlı. Eklemek için onay kutusunu işaretleyip tekrar basın.")
            else:
                with st.spinner(f"{len(gecerli_toplar)} top stoğa kaydediliyor..."):
                    kartela_ek_not = ""
                    if yeni_kalite_mi or yeni_renk_mi:
                        _kartela_yeni_kayit_ekle(
                            df_kartela,
                            kesin_kalite_adi,
                            kesin_renk_no,
                            kesin_renk_adi,
                            aktif_kullanici,
                        )
                        kartela_ek_not = " (🆕 Kartelaya da eklendi)"

                    toplar_baslik_kontrol()
                    yeni_id = int(pd.to_numeric(df_toplar["id"]).max()) if not df_toplar.empty else 0
                    zaman = simdi_damga()
                    eklenecek_satirlar = []
                    for mt_val, kg_val, bk_val in gecerli_toplar:
                        yeni_id += 1
                        eklenecek_satirlar.append([
                            yeni_id,
                            kesin_renk_no,
                            m_boyahane.strip() or "Manuel Giriş",
                            "-",
                            tr_sayi_yaz(mt_val),
                            tr_sayi_yaz(kg_val),
                            m_hedef_durum,
                            bk_val,
                            aktif_kullanici,
                            zaman,
                            m_raf.strip(),
                            m_konum_notu.strip(),
                        ])

                    ws_toplar.append_rows(eklenecek_satirlar, value_input_option="USER_ENTERED")

                st.session_state["manuel_k_sayac"] += 1
                onbellegi_temizle()
                toplam_eklenen_mt = sum(x[0] for x in gecerli_toplar)
                renk_gosterim = f"{kesin_renk_no} {kesin_renk_adi}".strip()
                havuz_etiket = "⚠️ Hatalı Havuzuna" if m_hedef_durum == "Hatalı" else "stoğa"
                st.session_state["basari_mesaji"] = (
                    f"✅ **{kesin_kalite_adi} — {renk_gosterim}** için **{len(gecerli_toplar)} top** "
                    f"(Toplam **{toplam_eklenen_mt:.2f} mt**) **{aktif_kullanici}** tarafından {havuz_etiket} eklendi!{kartela_ek_not}"
                )
                st.rerun()

    # -----------------------------------------------------------------------
    # 4. SEKME: KARTELA / NUMUNE / FİRE METRE DÜŞÜMÜ
    # -----------------------------------------------------------------------
    elif secili_sekme == "✂️ Numune / Fire Düşümü":
        st.markdown("#### ✂️ Kartela / Numune Kesimi & Fire Metre Düşümü")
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

    # -----------------------------------------------------------------------
    # 5. SEKME: HAZIR STOK LİSTESİ GÖRSELİ
    # -----------------------------------------------------------------------
    elif secili_sekme == "🖼️ Hazır Stok Görseli":
        st.markdown("#### 🖼️ Hazır Stok Listesi Görseli (Ürün & Renk Bazlı)")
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
                kalite_secenekleri_katalog = sorted(hazir_stok_ozet["kalite_ad"].unique().tolist(), key=_tr_alfabetik_anahtar)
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

    # -----------------------------------------------------------------------
    # 6. SEKME: TOPLU TOP SİLME (YALNIZCA ADMIN)
    # -----------------------------------------------------------------------
    elif secili_sekme == "🗑️ Toplu Top Sil" and admin_mi:
        st.markdown("#### 🗑️ Yanlış Girilen Topları Toplu Sil (Admin)")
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
