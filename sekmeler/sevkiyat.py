import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
from datetime import datetime
import gspread

from config_db import (
    ws_toplar,
    ws_sevkiyat,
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
    barkod_temizle,
    sonraki_fis_no_getir,
)
from pdf_service import pdf_olustur
from email_service import ceki_listesi_otomatik_mail_gonder

_TR_ALFABE = "0123456789abcçdefgğhıijklmnoöprsştuüvyzqwx"
_TR_SIRA_MAP = {ch: idx for idx, ch in enumerate(_TR_ALFABE)}


def _tr_alfabetik_anahtar(metin):
    s = tr_kucuk(str(metin or "").strip())
    return tuple(_TR_SIRA_MAP.get(ch, 100 + ord(ch)) for ch in s)


def kamera_barkod_tarayici_ciz():
    html_kod = """
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        html, body {
            margin: 0;
            padding: 0;
            width: 100%;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: transparent;
        }
        .kutu {
            border: 1px solid #d0d7de;
            border-radius: 10px;
            padding: 10px;
            background: #f8fafc;
        }
        .ust-bar {
            display: flex;
            gap: 8px;
            align-items: center;
        }
        button {
            flex: 1;
            height: 44px;
            border: none;
            border-radius: 8px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            color: white;
        }
        #btnBaslat { background-color: #0d6efd; }
        #btnDurdur { background-color: #dc3545; display: none; }
        #videoAlani {
            position: relative;
            width: 100%;
            margin-top: 8px;
            display: none;
            border-radius: 8px;
            overflow: hidden;
            background: #000;
        }
        video {
            width: 100%;
            max-height: 220px;
            object-fit: cover;
            display: block;
        }
        .nisangah {
            position: absolute;
            top: 50%;
            left: 10%;
            right: 10%;
            height: 2px;
            background: rgba(255, 59, 48, 0.85);
            box-shadow: 0 0 8px #ff3b30;
        }
        #durumMetni {
            margin-top: 6px;
            font-size: 13px;
            color: #334155;
            font-weight: 500;
        }
    </style>
    </head>
    <body>
    <div class="kutu">
        <div class="ust-bar">
            <button id="btnBaslat" type="button">📷 Kamera ile Barkod Okut</button>
            <button id="btnDurdur" type="button">⏹️ Kamerayı Kapat</button>
        </div>
        <div id="videoAlani">
            <video id="kameraVideo" playsinline muted></video>
            <div class="nisangah"></div>
        </div>
        <div id="durumMetni">Kamerayı açıp top etiketindeki barkoda tutun.</div>
    </div>
    <script>
    let stream = null;
    let taramaAktif = false;
    let sonOkunan = "";
    let sonOkumaZamani = 0;

    const btnBaslat = document.getElementById("btnBaslat");
    const btnDurdur = document.getElementById("btnDurdur");
    const videoAlani = document.getElementById("videoAlani");
    const video = document.getElementById("kameraVideo");
    const durumMetni = document.getElementById("durumMetni");

    function streamlitInputaYaz(kod) {
        const doc = window.parent.document;
        const input = doc.querySelector('input[aria-label="Okunan / Girilen Barkod No"]');
        if (!input) return;
        const setter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, "value").set;
        setter.call(input, kod);
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        setTimeout(() => {
            input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
        }, 50);
    }

    function bipSesiCal() {
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.value = 1046;
            gain.gain.value = 0.15;
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start();
            osc.stop(ctx.currentTime + 0.12);
        } catch (e) {}
    }

    function kamerayiDurdur() {
        taramaAktif = false;
        if (stream) {
            stream.getTracks().forEach(t => t.stop());
            stream = null;
        }
        videoAlani.style.display = "none";
        btnDurdur.style.display = "none";
        btnBaslat.style.display = "block";
        durumMetni.innerText = "Kamera kapatıldı.";
    }

    btnDurdur.addEventListener("click", kamerayiDurdur);

    btnBaslat.addEventListener("click", async () => {
        if (!("BarcodeDetector" in window)) {
            durumMetni.innerText = "⚠️ Bu tarayıcı canlı kamera barkod okumayı desteklemiyor. Chrome (Android) kullanın veya aşağıya barkodu yazın.";
            return;
        }
        try {
            stream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
                audio: false
            });
            video.srcObject = stream;
            await video.play();
            videoAlani.style.display = "block";
            btnBaslat.style.display = "none";
            btnDurdur.style.display = "block";
            durumMetni.innerText = "🔍 Barkod aranıyor... Kırmızı çizgiyi barkoda hizalayın.";
            taramaAktif = true;

            const detector = new window.BarcodeDetector({
                formats: ["code_128", "code_39", "ean_13", "ean_8", "qr_code", "itf", "codabar", "upc_a", "upc_e"]
            });

            const tara = async () => {
                if (!taramaAktif) return;
                try {
                    if (video.readyState === video.HAVE_ENOUGH_DATA) {
                        const barkodlar = await detector.detect(video);
                        if (barkodlar.length > 0) {
                            const raw = (barkodlar[0].rawValue || "").trim();
                            const simdi = Date.now();
                            if (raw && (raw !== sonOkunan || (simdi - sonOkumaZamani) > 2200)) {
                                sonOkunan = raw;
                                sonOkumaZamani = simdi;
                                if (navigator.vibrate) navigator.vibrate(120);
                                bipSesiCal();
                                durumMetni.innerText = "✅ Okundu: " + raw + " (Sepete aktarılıyor...)";
                                streamlitInputaYaz(raw);
                            }
                        }
                    }
                } catch (err) {}
                if (taramaAktif) requestAnimationFrame(tara);
            };
            requestAnimationFrame(tara);
        } catch (err) {
            durumMetni.innerText = "❌ Kamera açılamadı: " + err.message;
        }
    });
    </script>
    </body>
    </html>
    """
    components.html(html_kod, height=285)


def render_sevkiyat(df_kartela, df_toplar, df_sevkiyat, df_musteriler, aktif_kullanici, aktif_sekme):
    st.subheader("🚚 Müşteriye Sevkiyat Çıkışı")
    if df_toplar.empty:
        st.info("Depoda stok bulunmuyor.")
        return

    df_toplar = df_toplar.copy()
    df_kartela = df_kartela.copy()
    df_toplar["id_str"] = df_toplar["id"].astype(str).str.strip()
    df_toplar["metre"] = df_toplar["metre"].apply(sayi_temizle)
    df_toplar["kg"] = df_toplar["kg"].apply(sayi_temizle)
    df_toplar["barkod_temiz"] = df_toplar["barkod"].apply(barkod_temizle) if "barkod" in df_toplar.columns else ""
    df_toplar["raf_no"] = df_toplar["raf_no"].fillna("").astype(str).str.strip() if "raf_no" in df_toplar.columns else ""
    df_toplar["konum_notu"] = df_toplar["konum_notu"].fillna("").astype(str).str.strip() if "konum_notu" in df_toplar.columns else ""

    depoda = df_toplar[df_toplar["durum"] == "Depoda"].copy()
    depoda["renk_no"] = depoda["renk_no"].astype(str)
    df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
    depoda = depoda.merge(df_kartela[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    depoda["kalite_ad"] = depoda["kalite_ad"].fillna("Tanımsız Kalite")
    depoda["renk_adi"] = depoda["renk_adi"].fillna("")

    if depoda.empty:
        st.warning("Depoda sevk edilecek top kalmadı.")
        return

    if "svk_sepet_idler" not in st.session_state:
        st.session_state["svk_sepet_idler"] = []
    if "svk_mus_sayac" not in st.session_state:
        st.session_state["svk_mus_sayac"] = 0

    depoda_id_set = set(depoda["id_str"].tolist())
    st.session_state["svk_sepet_idler"] = [tid for tid in st.session_state["svk_sepet_idler"] if tid in depoda_id_set]

    c1, c2, c3 = st.columns([2, 1, 1.5])
    with c1:
        firma, yeni_svk_musteri, svk_musteri_detay = musteri_secici_bileseni(
            df_musteriler,
            df_sevkiyat,
            f"svk_{st.session_state['svk_mus_sayac']}",
            "1. Müşteri / Firma Seçin veya Adını Yazın",
        )
    with c2:
        fis_no = st.text_input("Fiş No", value=sonraki_fis_no_getir(df_sevkiyat), key="svk_fis_no")
    with c3:
        svk_ambar_adi = st.text_input("Ambar / Nakliyeci", placeholder="Örn: Bursa Ambar...", key="svk_ambar_adi")

    with st.expander("📷 Barkod Okutarak Top Ekle (Kamera / El Terminali)", expanded=False):
        kamera_barkod_tarayici_ciz()

        def barkod_giris_islendi():
            girilen = barkod_temizle(st.session_state.get("svk_barkod_input", ""))
            if not girilen:
                return
            st.session_state["svk_barkod_input"] = ""
            eslesen_depoda = depoda[depoda["barkod_temiz"] == girilen]
            if not eslesen_depoda.empty:
                bulunan_id = str(eslesen_depoda.iloc[0]["id_str"])
                if bulunan_id in st.session_state["svk_sepet_idler"]:
                    st.session_state["barkod_uyari"] = ("warning", f"⚠️ **{girilen}** barkodlu top (ID #{bulunan_id}) zaten sepette!")
                else:
                    st.session_state["svk_sepet_idler"].append(bulunan_id)
                    k_bilgi = eslesen_depoda.iloc[0]["kalite_ad"]
                    mt_bilgi = float(eslesen_depoda.iloc[0]["metre"])
                    st.session_state["barkod_uyari"] = ("success", f"✅ Sepete Eklendi: **{girilen}** ({k_bilgi} - {mt_bilgi:.2f} mt)")
                    if "svk_aktif_filtre" in st.session_state:
                        del st.session_state["svk_aktif_filtre"]
            else:
                sevk_kontrol = df_toplar[(df_toplar["barkod_temiz"] == girilen) & (df_toplar["durum"] != "Depoda")]
                if not sevk_kontrol.empty:
                    st.session_state["barkod_uyari"] = ("error", f"❌ **{girilen}** barkodlu top daha önce sevk edilmiş!")
                else:
                    st.session_state["barkod_uyari"] = ("error", f"❌ **{girilen}** barkodu depodaki toplar arasında bulunamadı! Aşağıdan manuel seçebilirsiniz.")

        st.text_input("Okunan / Girilen Barkod No", placeholder="Kamera otomatik doldurur veya barkodu yazıp Enter'a basın...", key="svk_barkod_input", on_change=barkod_giris_islendi)

        if "barkod_uyari" in st.session_state:
            tip, mesaj = st.session_state["barkod_uyari"]
            if tip == "success":
                st.success(mesaj)
            elif tip == "warning":
                st.warning(mesaj)
            else:
                st.error(mesaj)
            del st.session_state["barkod_uyari"]

    st.markdown("#### 📋 Manuel Top Seçimi")
    sc1, sc2, sc3, sc4 = st.columns([1.4, 1.3, 1.1, 1.1])
    with sc1:
        sec_svk_kalite = st.selectbox(
            "Kumaş Kalitesi",
            options=sorted(depoda["kalite_ad"].unique().tolist(), key=_tr_alfabetik_anahtar),
            index=None,
            placeholder="Kumaş kalitesi yazarak arayın veya seçin...",
            key=f"svk_kalite_sec_{st.session_state['svk_mus_sayac']}",
        )

    if not sec_svk_kalite:
        st.caption("Top listesini görmek için yukarıdan kumaş kalitesini seçin veya yukarıdaki barkod alanını kullanın.")
    else:
        kalite_stok = depoda[depoda["kalite_ad"] == sec_svk_kalite].copy()
        kalite_stok["renk_secenek"] = kalite_stok["renk_no"] + (" (" + kalite_stok["renk_adi"] + ")").where(kalite_stok["renk_adi"] != "", "")
        with sc2:
            sec_svk_renk = st.selectbox(
                "Renk",
                ["Tümü"] + sorted(kalite_stok["renk_secenek"].unique().tolist(), key=_tr_alfabetik_anahtar),
                key="svk_renk_sec",
            )
        with sc3:
            svk_raf_ara = st.text_input("🗄️ Raf / Barkod Ara", placeholder="Örn: A-12, barkod...", key="svk_manuel_raf_ara")
        with sc4:
            svk_top_sirala = st.selectbox(
                "Sıralama",
                ["Raf / Konum (A → Z)", "Metre (Büyük → Küçük)", "Metre (Küçük → Büyük)", "Top ID (Yeni → Eski)"],
                key="svk_manuel_top_sirala",
            )

        filtrelenmis_stok = kalite_stok[kalite_stok["renk_no"] == sec_svk_renk.split(" (")[0].strip()].copy() if sec_svk_renk != "Tümü" else kalite_stok.copy()
        if svk_raf_ara.strip():
            rq = tr_kucuk(svk_raf_ara.strip())
            filtrelenmis_stok = filtrelenmis_stok[
                filtrelenmis_stok["raf_no"].apply(lambda x: rq in tr_kucuk(x)) |
                filtrelenmis_stok["konum_notu"].apply(lambda x: rq in tr_kucuk(x)) |
                filtrelenmis_stok["barkod_temiz"].apply(lambda x: rq in tr_kucuk(x)) |
                filtrelenmis_stok["id_str"].apply(lambda x: rq in tr_kucuk(x))
            ].copy()

        filtrelenmis_stok["id_num"] = pd.to_numeric(filtrelenmis_stok["id"], errors="coerce").fillna(0).astype(int)
        if svk_top_sirala == "Raf / Konum (A → Z)":
            filtrelenmis_stok = filtrelenmis_stok.sort_values(
                by=["raf_no", "renk_no", "id_num"],
                key=lambda s: s.map(_tr_alfabetik_anahtar) if s.name != "id_num" else s,
            )
        elif svk_top_sirala == "Metre (Büyük → Küçük)":
            filtrelenmis_stok = filtrelenmis_stok.sort_values("metre", ascending=False)
        elif svk_top_sirala == "Metre (Küçük → Büyük)":
            filtrelenmis_stok = filtrelenmis_stok.sort_values("metre", ascending=True)
        else:
            filtrelenmis_stok = filtrelenmis_stok.sort_values("id_num", ascending=False)

        filtre_anahtari = f"{sec_svk_kalite}_{sec_svk_renk}_{svk_raf_ara.strip()}_{svk_top_sirala}"
        mevcut_idler_listesi = filtrelenmis_stok["id_num"].tolist()
        sepet_int_set = {int(x) for x in st.session_state["svk_sepet_idler"] if str(x).isdigit()}

        if st.session_state.get("svk_aktif_filtre") != filtre_anahtari or st.session_state.get("svk_aktif_idler_map", []) != mevcut_idler_listesi:
            st.session_state["svk_aktif_filtre"] = filtre_anahtari
            st.session_state["svk_aktif_idler_map"] = mevcut_idler_listesi
            st.session_state["svk_tumunu_sec_chk"] = all(tid in sepet_int_set for tid in mevcut_idler_listesi) and len(mevcut_idler_listesi) > 0

            renk_kisa_etiket = [
                f"{r_no} {r_ad}".strip() if r_ad else str(r_no)
                for r_no, r_ad in zip(filtrelenmis_stok["renk_no"].values, filtrelenmis_stok["renk_adi"].values)
            ]
            barkod_kisa_etiket = [
                b if b else f"#{tid}"
                for b, tid in zip(filtrelenmis_stok["barkod_temiz"].values, mevcut_idler_listesi)
            ]
            yer_etiketleri = [
                " | ".join([p for p in [f"Raf:{rf}" if rf else "", kn] if p]) or "-"
                for rf, kn in zip(filtrelenmis_stok["raf_no"].values, filtrelenmis_stok["konum_notu"].values)
            ]
            st.session_state["svk_tablo_df"] = pd.DataFrame({
                "Seç": [tid in sepet_int_set for tid in mevcut_idler_listesi],
                "Metre": filtrelenmis_stok["metre"].values,
                "Renk": renk_kisa_etiket,
                "Raf / Konum": yer_etiketleri,
                "Barkod / Top": barkod_kisa_etiket,
            })

        def tumunu_sec_degisti():
            durum = st.session_state["svk_tumunu_sec_chk"]
            df_tmp = st.session_state["svk_tablo_df"].copy()
            df_tmp["Seç"] = durum
            st.session_state["svk_tablo_df"] = df_tmp
            guncel_sepet = set(st.session_state["svk_sepet_idler"])
            for tid in st.session_state.get("svk_aktif_idler_map", []):
                if durum:
                    guncel_sepet.add(str(tid))
                else:
                    guncel_sepet.discard(str(tid))
            st.session_state["svk_sepet_idler"] = list(guncel_sepet)
            if "svk_editor_widget" in st.session_state:
                del st.session_state["svk_editor_widget"]

        toplam_filt_mt = float(filtrelenmis_stok["metre"].sum())
        st.checkbox(f"Tümünü Seç ({len(mevcut_idler_listesi)} Top — {toplam_filt_mt:.2f} mt)", key="svk_tumunu_sec_chk", on_change=tumunu_sec_degisti)
        kompakt_yukseklik = min(320, max(125, 38 + len(st.session_state["svk_tablo_df"]) * 35))

        def secili_satiri_sari_boya(row):
            if bool(row.get("Seç", False)):
                return ["background-color: #FEF08A; color: #713F12; font-weight: 600;"] * len(row)
            return [""] * len(row)

        styler_tablo = st.session_state["svk_tablo_df"].style.apply(secili_satiri_sari_boya, axis=1)

        duzenlenen_secim = st.data_editor(
            styler_tablo, use_container_width=True, hide_index=True, height=kompakt_yukseklik,
            disabled=["Metre", "Renk", "Raf / Konum", "Barkod / Top"],
            column_config={
                "Seç": st.column_config.CheckboxColumn("Seç", default=False, width="small"),
                "Metre": st.column_config.NumberColumn("Metre (mt)", format="%.2f", width="small"),
                "Renk": st.column_config.TextColumn("Renk", width="medium"),
                "Raf / Konum": st.column_config.TextColumn("Raf / Konum", width="small"),
                "Barkod / Top": st.column_config.TextColumn("Barkod / Top", width="small"),
            },
            key="svk_editor_widget"
        )

        aktif_idler_sirali = [str(x) for x in st.session_state.get("svk_aktif_idler_map", [])]
        secili_bayraklar = duzenlenen_secim["Seç"].tolist()
        tablo_secililer_str = {
            aktif_idler_sirali[i]
            for i in range(min(len(aktif_idler_sirali), len(secili_bayraklar)))
            if secili_bayraklar[i]
        }
        yeni_sepet = [tid for tid in st.session_state["svk_sepet_idler"] if tid not in aktif_idler_sirali]
        for tid in aktif_idler_sirali:
            if tid in tablo_secililer_str:
                yeni_sepet.append(tid)

        if st.session_state["svk_tablo_df"]["Seç"].tolist() != secili_bayraklar:
            st.session_state["svk_tablo_df"]["Seç"] = secili_bayraklar
            st.session_state["svk_sepet_idler"] = yeni_sepet
            st.rerun()

        st.session_state["svk_sepet_idler"] = yeni_sepet

    secili_idler = st.session_state["svk_sepet_idler"]
    sepet_df = depoda[depoda["id_str"].isin(secili_idler)].copy()

    st.markdown("---")
    st.markdown("#### 🛒 Sevk Sepeti")

    if not sepet_df.empty:
        st.success(f"🛒 **Seçilen:** {len(sepet_df)} Top  |  **{float(sepet_df['metre'].sum()):.2f} mt**  |  **{float(sepet_df['kg'].sum()):.2f} kg**")
        sepet_yer = [
            " | ".join([p for p in [f"Raf:{rf}" if rf else "", kn] if p]) or "-"
            for rf, kn in zip(sepet_df["raf_no"].values, sepet_df["konum_notu"].values)
        ]
        st.dataframe(pd.DataFrame({
            "Metre (mt)": sepet_df["metre"],
            "Kalite": sepet_df["kalite_ad"],
            "Renk": sepet_df["renk_no"] + (" " + sepet_df["renk_adi"]).where(sepet_df["renk_adi"] != "", ""),
            "Raf / Konum": sepet_yer,
            "Barkod": sepet_df["barkod_temiz"].replace("", "-"),
        }), use_container_width=True, hide_index=True)

        if st.button("🧹 Sepeti Temizle", use_container_width=True, key="btn_sepet_temizle"):
            st.session_state["svk_sepet_idler"] = []
            if "svk_aktif_filtre" in st.session_state:
                del st.session_state["svk_aktif_filtre"]
            st.rerun()
    else:
        st.info("Sepet boş. Yukarıdaki listeden kutucuklara dokunarak topları seçin.")

    parca_kesim = st.checkbox("Tek toptan parça kesilecek")
    kesilecek_mt = 0.0
    if parca_kesim and len(sepet_df) == 1:
        tek_mt = float(sepet_df.iloc[0]["metre"])
        kesilecek_mt = st.number_input("Kesilecek Metre", min_value=0.1, max_value=tek_mt, step=1.0)

    if st.button("🚚 Sevkiyatı Onayla", type="primary", use_container_width=True):
        if not firma or sepet_df.empty:
            st.error("Müşteri seçimi ve en az 1 top eklenmesi zorunludur.")
        else:
            yeni_musteri_eklendi_notu = ""
            with st.spinner("Sevkiyat işleniyor ve çeki listesi gönderiliyor..."):
                sevkiyat_baslik_kontrol()
                if firma and yeni_musteri_sisteme_kaydet(df_musteriler, firma, svk_musteri_detay, aktif_kullanici):
                    yeni_musteri_eklendi_notu = f" (🆕 '{firma}' yeni müşteri olarak sisteme eklendi!)"

                tarih = datetime.now().strftime("%d.%m.%Y")
                zaman_damgasi = simdi_damga()
                son_svk_id = int(pd.to_numeric(df_sevkiyat["id"]).max()) if not df_sevkiyat.empty else 0
                svk_rows, pdf_satirlari, guncellenecek_hucreler = [], [], []
                tum_idler = ws_toplar.col_values(1)

                for hedef_id in secili_idler:
                    eslesen_satirlar = depoda[depoda["id_str"] == str(hedef_id)]
                    if eslesen_satirlar.empty:
                        continue
                    satir = eslesen_satirlar.iloc[0]
                    satir_no = tum_idler.index(str(hedef_id)) + 1

                    if parca_kesim and len(secili_idler) == 1 and kesilecek_mt < float(satir["metre"]):
                        oran = kesilecek_mt / float(satir["metre"])
                        svk_mt = round(kesilecek_mt, 2)
                        svk_kg = round(float(satir["kg"]) * oran, 2)
                        guncellenecek_hucreler.append(gspread.Cell(satir_no, 5, tr_sayi_yaz(round(float(satir["metre"]) - svk_mt, 2))))
                        guncellenecek_hucreler.append(gspread.Cell(satir_no, 6, tr_sayi_yaz(round(float(satir["kg"]) - svk_kg, 2))))
                    else:
                        svk_mt, svk_kg = float(satir["metre"]), float(satir["kg"])
                        guncellenecek_hucreler.append(gspread.Cell(satir_no, 7, "Sevk Edildi"))

                    son_svk_id += 1
                    svk_rows.append([son_svk_id, fis_no.strip(), tarih, firma, satir["renk_no"], tr_sayi_yaz(svk_mt), tr_sayi_yaz(svk_kg), int(hedef_id), aktif_kullanici, zaman_damgasi])
                    pdf_satirlari.append({"Barkod": str(satir["barkod_temiz"]), "Kalite Adı": str(satir["kalite_ad"]), "Renk No": str(satir["renk_no"]), "Renk Adı": str(satir["renk_adi"]), "Metre (mt)": svk_mt, "Kilo (kg)": svk_kg})

                if guncellenecek_hucreler:
                    ws_toplar.update_cells(guncellenecek_hucreler, value_input_option="USER_ENTERED")
                ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")

                ceki_df_anlik = pd.DataFrame(pdf_satirlari)
                pdf_bytes_anlik = pdf_olustur(ceki_df_anlik, fis_no.strip(), firma, tarih)
                guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma]).strip()
                dosya_adi_anlik = f"Ceki_Listesi_{fis_no.strip()}_{guvenli_f}.pdf"

                # Müşteri e-postasını bul ve hem müşteriye hem muhasebe@haccartekstil.com'a PDF gönder
                musteri_eposta = str(svk_musteri_detay.get("eposta", "")).strip()
                if not musteri_eposta and not df_musteriler.empty and "eposta" in df_musteriler.columns:
                    eslesen_m = df_musteriler[df_musteriler["firma_adi"].astype(str).apply(lambda x: tr_kucuk(x.strip()) == tr_kucuk(firma.strip()))]
                    if not eslesen_m.empty:
                        musteri_eposta = str(eslesen_m.iloc[0]["eposta"]).strip()

                mail_ok, mail_bilgi = ceki_listesi_otomatik_mail_gonder(
                    musteri_eposta=musteri_eposta,
                    firma_adi=firma,
                    fis_no=fis_no.strip(),
                    tarih=tarih,
                    top_sayisi=len(ceki_df_anlik),
                    toplam_mt=float(ceki_df_anlik["Metre (mt)"].sum()),
                    toplam_kg=float(ceki_df_anlik["Kilo (kg)"].sum()),
                    pdf_bytes=pdf_bytes_anlik,
                    dosya_adi=dosya_adi_anlik,
                    ambar_adi=svk_ambar_adi.strip(),
                )

            onbellegi_temizle()
            st.session_state["svk_sepet_idler"] = []
            st.session_state["svk_mus_sayac"] += 1
            if "svk_aktif_filtre" in st.session_state:
                del st.session_state["svk_aktif_filtre"]

            st.session_state["son_sevkiyat_wa"] = {
                "sekme": aktif_sekme,
                "fis_no": fis_no.strip(),
                "firma": firma,
                "telefon": svk_musteri_detay.get("telefon", ""),
                "ambar": svk_ambar_adi.strip(),
                "top_sayisi": len(ceki_df_anlik),
                "toplam_mt": float(ceki_df_anlik["Metre (mt)"].sum()),
                "pdf_bytes": pdf_bytes_anlik,
                "dosya_adi": dosya_adi_anlik
            }
            mail_ozet_notu = f" | 📧 {mail_bilgi}" if mail_ok else f" | ⚠️ {mail_bilgi}"
            st.session_state["basari_mesaji"] = f"✅ Sevkiyat (Fiş No: {fis_no.strip()} → {firma}) **{aktif_kullanici}** tarafından tamamlandı!{yeni_musteri_eklendi_notu}{mail_ozet_notu}"
            st.rerun()
