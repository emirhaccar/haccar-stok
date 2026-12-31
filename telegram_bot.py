import threading
import time
import uuid
import json
import difflib
import re
import pandas as pd
import streamlit as st
import gspread
import telebot
from telebot import types

from config_db import (
    ws_kartela,
    ws_eslestirme,
    ws_toplar,
    ws_sevkiyat,
    ws_musteriler,
    KARTELA_KOLONLARI,
    ESLESTIRME_KOLONLARI,
    TOPLAR_KOLONLARI,
    SEVKIYAT_KOLONLARI,
    MUSTERI_KOLONLARI,
    kolonlari_tamamla,
    toplar_baslik_kontrol,
    sevkiyat_baslik_kontrol,
    _secrets_den_deger_bul,
)
from utils import (
    simdi_damga,
    sayi_temizle,
    tr_sayi_yaz,
    tr_kucuk,
    barkod_temizle,
    sonraki_fis_no_getir,
)
from ai_ocr import fisi_yapay_zeka_ile_oku
from pdf_service import pdf_olustur
from email_service import ceki_listesi_otomatik_mail_gonder

_BEKLEYEN_ISLEMLER = {}
_KULLANICI_ADIM_BEKLEYEN = {}
_ISLEM_KILIDI = threading.Lock()


def _ws_to_df_bot(ws, beklenen_kolonlar):
    kayitlar = ws.get_all_values()
    if not kayitlar:
        return pd.DataFrame(columns=beklenen_kolonlar)
    basliklar = [str(b).strip() for b in kayitlar[0]]
    satirlar = kayitlar[1:]
    if not satirlar:
        df = pd.DataFrame(columns=basliklar)
    else:
        max_len = len(basliklar)
        duz = [
            (s + [""] * (max_len - len(s))) if len(s) < max_len else s[:max_len]
            for s in satirlar
        ]
        df = pd.DataFrame(duz, columns=basliklar)
    for col in beklenen_kolonlar:
        if col not in df.columns:
            df[col] = ""
    return df


def _sahte_barkod_temizle(toplar_listesi):
    if not toplar_listesi:
        return []
    temiz = [barkod_temizle(t.get("barkod", "")) for t in toplar_listesi]
    dolu = [b for b in temiz if b]
    if not dolu:
        return toplar_listesi
    if (len(dolu) >= 2 and len(set(dolu)) == 1) or all(b.isdigit() and len(b) <= 3 for b in dolu):
        for t in toplar_listesi:
            t["barkod"] = ""
    return toplar_listesi


def _yetkili_idler_getir():
    ham = _secrets_den_deger_bul(["TELEGRAM_YETKILI_IDLER", "yetkili_idler", "allowed_ids"])
    idler = set()
    for parca in ham.replace(";", ",").split(","):
        p = parca.strip()
        if p.lstrip("-").isdigit():
            idler.add(int(p))
    return idler


def _metin_normalize_tr(metin):
    tr_map = str.maketrans("çğıöşüâîû", "cgiosuaiu")
    s = tr_kucuk(str(metin or "").strip()).translate(tr_map)
    return re.sub(r"[^\w\s]", " ", s).strip()


def _akilli_kartela_adaylari_bul(sorgu_metni, df_kartela, df_depoda=None, max_aday=5):
    """
    Kumaş veya renk tam yazılmasa bile (ör. 'tafta siyah', 'organze ekru', '5321')
    kartela ve depodaki stokla bulanık (fuzzy) + kelime bazlı eşleştirme yapar.
    Dönüş: [(skor, renk_no, kalite_ad, renk_adi, depoda_top_sayisi, depoda_mt), ...]
    """
    if df_kartela.empty:
        return []

    krt = df_kartela.copy()
    krt["renk_no"] = krt["renk_no"].astype(str).str.strip()
    krt["kalite_ad"] = krt["kalite_ad"].fillna("").astype(str).str.strip()
    krt["renk_adi"] = krt["renk_adi"].fillna("").astype(str).str.strip()
    krt = krt[krt["renk_no"] != ""].drop_duplicates(subset=["renk_no"])

    stok_map = {}
    if df_depoda is not None and not df_depoda.empty:
        for r_no, grp in df_depoda.groupby("renk_no"):
            stok_map[str(r_no).strip()] = (len(grp), float(grp["metre_num"].sum()))

    q_norm = _metin_normalize_tr(sorgu_metni)
    stop_words = {"ne", "kadar", "var", "kac", "top", "metre", "mt", "stok", "durumu", "gonder", "ayir", "sevk", "et", "kumas", "renk"}
    q_kelimeler = [w for w in q_norm.split() if w and w not in stop_words]

    if not q_kelimeler:
        return []

    adaylar = []
    for _, r in krt.iterrows():
        r_no = r["renk_no"]
        k_ad = r["kalite_ad"]
        r_ad = r["renk_adi"]
        tam_metin = _metin_normalize_tr(f"{r_no} {k_ad} {r_ad}")
        tam_kelimeler = tam_metin.split()

        if _metin_normalize_tr(r_no) == q_norm:
            skor = 1.0
        else:
            kelime_skorlari = []
            for qw in q_kelimeler:
                if qw in tam_kelimeler:
                    kelime_skorlari.append(1.0)
                elif any(qw in tw or tw in qw for tw in tam_kelimeler if len(qw) >= 3 and len(tw) >= 3):
                    kelime_skorlari.append(0.88)
                else:
                    en_iyi_w = max(
                        [difflib.SequenceMatcher(None, qw, tw).ratio() for tw in tam_kelimeler] or [0.0]
                    )
                    kelime_skorlari.append(en_iyi_w)
            skor = sum(kelime_skorlari) / len(kelime_skorlari)

        if skor >= 0.58:
            t_adet, t_mt = stok_map.get(r_no, (0, 0.0))
            adaylar.append((round(skor, 3), r_no, k_ad, r_ad, t_adet, t_mt))

    adaylar.sort(key=lambda x: (x[0], x[4] > 0, x[5]), reverse=True)
    return adaylar[:max_aday]


def _akilli_musteri_bul(firma_sorgu, df_musteriler):
    if not firma_sorgu or df_musteriler.empty or "firma_adi" not in df_musteriler.columns:
        return firma_sorgu, "", False

    qf = _metin_normalize_tr(firma_sorgu)
    en_iyi_skor = 0.0
    en_iyi_ad = firma_sorgu
    en_iyi_mail = ""

    for _, r in df_musteriler.iterrows():
        f_ad = str(r.get("firma_adi", "")).strip()
        if not f_ad:
            continue
        fn = _metin_normalize_tr(f_ad)
        if qf == fn or qf in fn:
            skor = 0.98 if qf == fn else 0.90
        else:
            skor = difflib.SequenceMatcher(None, qf, fn).ratio()
        if skor > en_iyi_skor:
            en_iyi_skor = skor
            en_iyi_ad = f_ad
            en_iyi_mail = str(r.get("eposta", "")).strip()

    if en_iyi_skor >= 0.65:
        return en_iyi_ad, en_iyi_mail, True
    return firma_sorgu, "", False


def _sistem_baglami_ozeti():
    """Gemini'ye mevcut kartela ve müşteri isimlerini verir ki eksik telaffuzları doğru tamamlasın."""
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)
    df_mus = _ws_to_df_bot(ws_musteriler, MUSTERI_KOLONLARI)

    kaliteler = sorted(list({str(x).strip() for x in df_krt["kalite_ad"].tolist() if str(x).strip()}))[:30]
    renkler = [
        f"{str(r['renk_no']).strip()}:{str(r['kalite_ad']).strip()} {str(r['renk_adi']).strip()}".strip()
        for _, r in df_krt.head(60).iterrows()
        if str(r.get("renk_no", "")).strip()
    ]
    musteriler = sorted(list({str(x).strip() for x in df_mus["firma_adi"].tolist() if str(x).strip()}))[:40]
    return ", ".join(kaliteler), ", ".join(renkler), ", ".join(musteriler)


def _gemini_ile_komut_coz(ses_bytes=None, mime_tipi="audio/ogg", metin_komut=None):
    api_key = _secrets_den_deger_bul(["GEMINI_API_KEY", "GOOGLE_API_KEY", "gemini_api_key"])
    if not api_key:
        return None, "⚠️ Secrets kasasında `GEMINI_API_KEY` bulunamadı."

    kalite_listesi, renk_listesi, musteri_listesi = _sistem_baglami_ozeti()

    prompt = (
        "Sen Haccar Tekstil'in akıllı stok ve sevkiyat asistanısın.\n"
        "Kullanıcı kumaş adını, renk adını veya müşteri adını tam söylememiş/kısaltmış olabilir.\n"
        f"Sistemdeki kayıtlı kaliteler: [{kalite_listesi}]\n"
        f"Sistemdeki kayıtlı renkler (Kod:Kalite Renk): [{renk_listesi}]\n"
        f"Sistemdeki kayıtlı müşteriler: [{musteri_listesi}]\n\n"
        "Gelen komutu analiz et ve YALNIZCA aşağıdaki JSON formatında yanıt ver:\n"
        "{\n"
        '  "transkript": "kullanıcının söylediklerinin veya yazdıklarının anlaşılır Türkçe metni",\n'
        '  "niyet": "stok" veya "sevkiyat",\n'
        '  "arama": "stok sorgusuysa eşleşen kalite/renk/kod (tüm stok isteniyorsa boş string)",\n'
        '  "firma": "sevkiyatsa en yakın müşteri adı",\n'
        '  "renk_veya_kalite": "sevkiyatsa eşleşen renk kodu veya kalite+renk",\n'
        '  "adet": 0,\n'
        '  "ambar": "sevkiyatsa ambar/nakliyeci adı (yoksa boş string)"\n'
        "}"
    )

    aday_modeller = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash-lite"]
    ham_cevap = ""
    son_hata = None

    for model_adi in aday_modeller:
        try:
            from google import genai
            from google.genai import types as gtypes
            client = genai.Client(api_key=api_key)
            if ses_bytes is not None:
                icerik = [prompt, gtypes.Part.from_bytes(data=ses_bytes, mime_type=mime_tipi)]
            else:
                icerik = [prompt, f"Kullanıcı mesajı: {metin_komut}"]

            resp = client.models.generate_content(
                model=model_adi,
                contents=icerik,
                config=gtypes.GenerateContentConfig(response_mime_type="application/json"),
            )
            ham_cevap = resp.text or ""
            if ham_cevap.strip():
                break
        except Exception as e:
            son_hata = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            time.sleep(0.8)

    if not ham_cevap.strip():
        raise RuntimeError(f"Yapay zeka yanıt vermedi: {son_hata}")

    temiz = ham_cevap.strip()
    if "```" in temiz:
        temiz = re.sub(r"^```[a-zA-Z]*\n?", "", temiz)
        temiz = re.sub(r"\n?```$", "", temiz).strip()

    return json.loads(temiz), None


def _stok_ozeti_hesapla(arama_metni=""):
    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI)
    df_kartela = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)

    if df_toplar.empty:
        return "📦 Depoda hiç kayıtlı top bulunmuyor.", None

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return "📦 Şu anda depoda hazır stok bulunmuyor.", None

    dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
    dep["metre_num"] = dep["metre"].apply(sayi_temizle)
    dep["kg_num"] = dep["kg"].apply(sayi_temizle)

    if not df_kartela.empty:
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str).str.strip()
        dep = dep.merge(df_kartela[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    else:
        dep["kalite_ad"] = ""
        dep["renk_adi"] = ""

    dep["kalite_ad"] = dep["kalite_ad"].fillna("Tanımsız Kalite").astype(str).str.strip()
    dep["renk_adi"] = dep["renk_adi"].fillna("").astype(str).str.strip()
    dep["raf_no"] = dep["raf_no"].fillna("").astype(str).str.strip()

    q = _metin_normalize_tr(arama_metni)
    secilen_renk_filtresi = None
    onay_markup = None

    if q and q not in ("tumu", "hepsi", "ozet", "stok", "stoklar"):
        kelimeler = [k for k in q.split() if k not in ("ne", "kadar", "var", "kac", "top", "metre", "stok", "durumu")]
        dep_tam = dep.copy()
        for k in kelimeler:
            dep_tam = dep_tam[
                dep_tam["kalite_ad"].apply(lambda x: k in _metin_normalize_tr(x))
                | dep_tam["renk_no"].apply(lambda x: k in _metin_normalize_tr(x))
                | dep_tam["renk_adi"].apply(lambda x: k in _metin_normalize_tr(x))
                | dep_tam["raf_no"].apply(lambda x: k in _metin_normalize_tr(x))
            ]

        if not dep_tam.empty:
            dep = dep_tam
        else:
            # Tam kelime eşleşmediyse akıllı bulanık kartela adaylarını bul ve onay butonları sun
            adaylar = _akilli_kartela_adaylari_bul(arama_metni, df_kartela, dep, max_aday=4)
            if not adaylar:
                return f"🔍 *'{arama_metni}'* aramasına uygun depoda stok bulunamadı.", None

            en_iyi = adaylar[0]
            secilen_renk_filtresi = f"{en_iyi[2]} — {en_iyi[1]} {en_iyi[3]}".strip()
            dep = dep[dep["renk_no"] == en_iyi[1]].copy()

            if len(adaylar) > 1:
                onay_markup = types.InlineKeyboardMarkup()
                for _, r_no, k_ad, r_ad, t_ad, t_mt in adaylar[1:]:
                    etiket = f"🔎 {r_no} • {k_ad} {r_ad} ({t_ad} Top)".strip()[:48]
                    onay_markup.row(
                        types.InlineKeyboardButton(etiket, callback_data=f"stoksorgu_{r_no}")
                    )

    if dep.empty:
        ek_not = f" (En yakın eşleşme: *{secilen_renk_filtresi}*)" if secilen_renk_filtresi else ""
        return f"🔍 *'{arama_metni}'*{ek_not} için depoda hazır top kalmamış.", onay_markup

    grp = dep.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False).agg(
        top_sayisi=("id", "count"),
        toplam_mt=("metre_num", "sum"),
        toplam_kg=("kg_num", "sum"),
    ).sort_values(by=["kalite_ad", "renk_no"])

    toplam_top = int(grp["top_sayisi"].sum())
    genel_mt = float(grp["toplam_mt"].sum())

    baslik_etiket = secilen_renk_filtresi or arama_metni.strip() or "Tümü"
    baslik = f"📦 *ANLIK DEPO STOĞU* ({baslik_etiket})\n"
    if secilen_renk_filtresi:
        baslik += f"💡 _'{arama_metni}' ifadesi akıllı eşleştirildi._\n"
    baslik += f"Toplam: *{toplam_top} Top* • *{genel_mt:,.2f} mt*\n"
    baslik += "────────────────────\n"

    satirlar = []
    for _, r in grp.head(35).iterrows():
        renk_etiket = f"{r['renk_no']} {r['renk_adi']}".strip()
        satirlar.append(
            f"• *{r['kalite_ad']}* — `{renk_etiket}`: *{int(r['top_sayisi'])} Top* ({float(r['toplam_mt']):,.2f} mt)"
        )

    if len(grp) > 35:
        satirlar.append(f"\n_...ve {len(grp) - 35} renk daha_")

    return baslik + "\n".join(satirlar), onay_markup


def _sevkiyat_hazirla_akilli(firma_aranan, renk_veya_kalite, istenen_adet, ambar_adi="", zorunlu_renk_no=None):
    if not firma_aranan or not renk_veya_kalite or istenen_adet <= 0:
        return None, None, (
            "⚠️ Eksik bilgi. Örnek kullanım:\n"
            "`/sevk İpekyol | 5321 | 3 | Bursa Anadolu Ambarı`\n"
            "veya sesli/yazılı: _\"İpekyol'a siyah taftadan 3 top gönder\"_"
        )

    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI)
    df_kartela = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)
    df_musteriler = _ws_to_df_bot(ws_musteriler, MUSTERI_KOLONLARI)
    df_sevkiyat = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI)

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return None, None, "📦 Depoda sevk edilecek top kalmadı."

    dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
    dep["metre_num"] = dep["metre"].apply(sayi_temizle)
    dep["kg_num"] = dep["kg"].apply(sayi_temizle)

    if not df_kartela.empty:
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str).str.strip()
        dep = dep.merge(df_kartela[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    else:
        dep["kalite_ad"] = ""
        dep["renk_adi"] = ""

    dep["kalite_ad"] = dep["kalite_ad"].fillna("Tanımsız Kalite").astype(str).str.strip()
    dep["renk_adi"] = dep["renk_adi"].fillna("").astype(str).str.strip()

    gercek_firma, musteri_eposta, musteri_eslesti = _akilli_musteri_bul(firma_aranan, df_musteriler)

    # 1) Zorunlu renk_no seçildiyse doğrudan onu al
    if zorunlu_renk_no:
        aday_toplar = dep[dep["renk_no"] == str(zorunlu_renk_no).strip()].copy()
        aday_kartelalar = _akilli_kartela_adaylari_bul(zorunlu_renk_no, df_kartela, dep, max_aday=1)
    else:
        aday_kartelalar = _akilli_kartela_adaylari_bul(renk_veya_kalite, df_kartela, dep, max_aday=5)
        if not aday_kartelalar:
            return None, None, f"❌ Kartelada veya depoda *'{renk_veya_kalite}'* ile eşleşen kumaş/renk bulunamadı."

        # Birden fazla olası kartela rengi varsa ve ilki %100 kesin değilse önce seçenek butonları sun
        if len(aday_kartelalar) > 1 and aday_kartelalar[0][0] < 0.96:
            secim_id = uuid.uuid4().hex[:10]
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[secim_id] = {
                    "tip": "sevk_renk_secim",
                    "firma": gercek_firma,
                    "adet": istenen_adet,
                    "ambar": ambar_adi,
                }
            markup = types.InlineKeyboardMarkup()
            for _, r_no, k_ad, r_ad, t_ad, t_mt in aday_kartelalar:
                lbl = f"{r_no} • {k_ad} {r_ad} ({t_ad} Top / {t_mt:.0f}m)".strip()[:50]
                markup.row(
                    types.InlineKeyboardButton(lbl, callback_data=f"svksec_{secim_id}_{r_no}")
                )
            markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{secim_id}"))
            soru_metni = (
                f"🤔 *'{renk_veya_kalite}'* için birden fazla eşleşme bulundu.\n"
                f"*{gercek_firma}* (*{istenen_adet} Top*) sevkiyatı için hangisini seçelim?"
            )
            return secim_id, markup, soru_metni

        secili_r_no = aday_kartelalar[0][1]
        aday_toplar = dep[dep["renk_no"] == secili_r_no].copy()

    if aday_toplar.empty:
        return None, None, f"❌ Seçilen renkte depoda hazır top bulunmuyor."

    aday_toplar["id_num"] = pd.to_numeric(aday_toplar["id"], errors="coerce").fillna(0).astype(int)
    aday_toplar = aday_toplar.sort_values(by="id_num")

    if len(aday_toplar) < istenen_adet:
        return None, None, (
            f"⚠️ Depoda bu renkten sadece *{len(aday_toplar)} Top* var "
            f"(siz *{istenen_adet} Top* istediniz)."
        )

    secilen_df = aday_toplar.head(istenen_adet).copy()
    fis_no = sonraki_fis_no_getir(df_sevkiyat)
    secilen_idler = [str(x).strip() for x in secilen_df["id"].tolist()]
    toplam_mt = float(secilen_df["metre_num"].sum())
    toplam_kg = float(secilen_df["kg_num"].sum())

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "sevkiyat",
            "firma": gercek_firma,
            "musteri_eposta": musteri_eposta,
            "fis_no": fis_no,
            "ambar": ambar_adi,
            "secilen_idler": secilen_idler,
            "satirlar": secilen_df.to_dict(orient="records"),
        }

    k_ad_ozet = str(secilen_df.iloc[0]["kalite_ad"])
    r_no_ozet = str(secilen_df.iloc[0]["renk_no"])
    r_ad_ozet = str(secilen_df.iloc[0]["renk_adi"])
    eslesme_notu = ""
    if _metin_normalize_tr(firma_aranan) != _metin_normalize_tr(gercek_firma) or (
        not zorunlu_renk_no and _metin_normalize_tr(renk_veya_kalite) != _metin_normalize_tr(r_no_ozet)
    ):
        eslesme_notu = f"🧠 _Akıllı Algılama: '{firma_aranan}' → *{gercek_firma}* | '{renk_veya_kalite}' → *{k_ad_ozet} ({r_no_ozet} {r_ad_ozet})*_\n\n"

    detay_satirlar = [
        f"• Top #{r['id']} — {r['kalite_ad']} ({r['renk_no']}) • *{float(r['metre_num']):.2f} mt*"
        for _, r in secilen_df.iterrows()
    ]
    ozet = (
        f"🚚 *SEVKİYAT HAZIRLIĞI (ONAY BEKLİYOR)*\n"
        f"{eslesme_notu}"
        f"• *Müşteri:* {gercek_firma}\n"
        f"• *Fiş No:* `{fis_no}`\n"
        f"• *Ambar:* {ambar_adi or '-'}\n"
        f"• *Toplam:* *{len(secilen_df)} Top* • *{toplam_mt:.2f} mt* • *{toplam_kg:.2f} kg*\n\n"
        + "\n".join(detay_satirlar)
    )

    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Sevkiyatı Onayla & PDF Gönder", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem):
    toplam_mt = sum(sayi_temizle(t.get("metre", 0)) for t in islem["toplar"])
    toplam_kg = sum(sayi_temizle(t.get("kg", 0)) for t in islem["toplar"])

    markup = types.InlineKeyboardMarkup()
    if islem.get("renk_no"):
        renk_etiket = f"{islem['renk_no']} — {islem.get('kartela_kalite', islem.get('kumas', ''))} {islem.get('kartela_renk_adi', '')}".strip()
        oneri_etiketi = "💡 *Akıllı Kartela Önerisi:* " if islem.get("akilli_oneri") else "✅ *Eşleşen Kartela:* "
        durum_satiri = f"{oneri_etiketi}`{renk_etiket}`\n_(Onaylarsanız boyahane kodu bu kartelaya bağlanır)_"
        markup.row(
            types.InlineKeyboardButton("✅ Bu Renkle Stoğa Ekle", callback_data=f"onay_{islem_id}"),
        )
        markup.row(
            types.InlineKeyboardButton("🔄 Başka Kartela Seç", callback_data=f"renksec_{islem_id}"),
            types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{islem_id}"),
        )
        markup.row(
            types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
        )
    else:
        durum_satiri = "⚠️ *Uyarı:* Bu boyahane renk kodu sistemde kayıtlı değil! Lütfen kartela seçin veya yeni açın:"
        markup.row(
            types.InlineKeyboardButton("📋 Mevcut Karteladan Seç", callback_data=f"renksec_{islem_id}"),
            types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{islem_id}"),
        )
        markup.row(
            types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
        )

    ozet = (
        f"📋 *BOYAHANE FİŞİ OKUNDU*\n"
        f"• *Boyahane:* {islem['boyahane']}\n"
        f"• *Fişteki Kumaş / Kod:* {islem.get('kumas') or '-'} / `{islem.get('b_kod') or '-'}`\n"
        f"• *Miktar:* *{len(islem['toplar'])} Top* • *{toplam_mt:.2f} mt* • *{toplam_kg:.2f} kg*\n\n"
        f"{durum_satiri}"
    )
    return ozet, markup


def _bot_dongusu_calistir(bot_token, yetkili_idler):
    bot = telebot.TeleBot(bot_token, parse_mode="Markdown")

    def yetkili_mi(message):
        uid = message.from_user.id if message.from_user else None
        if not yetkili_idler:
            return False
        return uid in yetkili_idler

    @bot.message_handler(commands=["start", "help", "yardim"])
    def cmd_start(message):
        if not yetkili_mi(message):
            bot.reply_to(message, f"⛔ Yetkisiz erişim. Telegram ID: `{message.from_user.id}`")
            return
        yardim = (
            "🧵 *Haccar Tekstil Akıllı Stok & Sevkiyat Botu*\n\n"
            "🎙️ *Doğal Sesli veya Yazılı Komut:*\n"
            "Tam isim ezberlemenize gerek yok; konuşur gibi yazın veya ses atın:\n"
            "• _\"Taftadan siyah kaç metre var?\"_\n"
            "• _\"İpekyol'a siyah süper taftadan 3 top çıkar, Bursa ambar\"_\n\n"
            "📸 *Boyahane Fişi Girişi:*\n"
            "Fiş fotoğrafını atın; en yakın kartela rengini akıllıca bulup onayınıza sunar."
        )
        bot.reply_to(message, yardim)

    @bot.message_handler(commands=["stok"])
    def cmd_stok(message):
        if not yetkili_mi(message):
            return
        aranan = message.text.replace("/stok", "", 1).strip()
        bekle = bot.reply_to(message, "⏳ Canlı depo stoğu kontrol ediliyor...")
        yanit, markup = _stok_ozeti_hesapla(aranan)
        bot.edit_message_text(yanit, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)

    @bot.message_handler(commands=["sevk"])
    def cmd_sevk(message):
        if not yetkili_mi(message):
            return
        icerik = message.text.replace("/sevk", "", 1).strip()
        bekle = bot.reply_to(message, "⏳ Depodaki uygun toplar hazırlanıyor...")
        parcalar = [p.strip() for p in icerik.split("|")]
        if len(parcalar) >= 3:
            try:
                adet = int(float(parcalar[2].replace(",", ".")))
            except ValueError:
                adet = 0
            _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(
                parcalar[0], parcalar[1], adet, parcalar[3] if len(parcalar) >= 4 else ""
            )
            bot.edit_message_text(mesaj_metni, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)
        else:
            cozum, hata = _gemini_ile_komut_coz(metin_komut=icerik)
            if hata or not cozum:
                bot.edit_message_text(hata or "⚠️ Komut anlaşılamadı.", chat_id=message.chat.id, message_id=bekle.message_id)
                return
            _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(
                str(cozum.get("firma", "")).strip(),
                str(cozum.get("renk_veya_kalite", "")).strip(),
                int(cozum.get("adet") or 0),
                str(cozum.get("ambar", "")).strip(),
            )
            bot.edit_message_text(mesaj_metni, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)

    @bot.message_handler(content_types=["voice", "audio"])
    def handle_voice(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "🎙️ Sesli mesaj dinleniyor ve akıllı eşleştiriliyor...")
        try:
            ses_obj = message.voice if message.voice else message.audio
            dosya_bilgi = bot.get_file(ses_obj.file_id)
            ses_bytes = bot.download_file(dosya_bilgi.file_path)
            mime = getattr(ses_obj, "mime_type", None) or "audio/ogg"

            cozum, hata = _gemini_ile_komut_coz(ses_bytes=ses_bytes, mime_tipi=mime)
            if hata or not cozum:
                bot.edit_message_text(hata or "⚠️ Ses anlaşılamadı.", chat_id=message.chat.id, message_id=bekle.message_id)
                return

            transkript = str(cozum.get("transkript", "")).strip()
            niyet = str(cozum.get("niyet", "stok")).strip().lower()

            if niyet == "sevkiyat":
                firma = str(cozum.get("firma", "")).strip()
                renk_k = str(cozum.get("renk_veya_kalite", "")).strip()
                adet = int(cozum.get("adet") or 0)
                ambar = str(cozum.get("ambar", "")).strip()

                _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(firma, renk_k, adet, ambar)
                bot.edit_message_text(
                    f"🗣️ _\"{transkript}\"_\n\n{mesaj_metni}",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                    reply_markup=markup,
                )
            else:
                aranan = str(cozum.get("arama", "")).strip() or transkript
                stok_yanit, markup = _stok_ozeti_hesapla(aranan)
                bot.edit_message_text(
                    f"🗣️ _\"{transkript}\"_\n\n{stok_yanit}",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                    reply_markup=markup,
                )
        except Exception as e:
            bot.edit_message_text(f"❌ Sesli komut işlenemedi: `{e}`", chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.message_handler(content_types=["photo"])
    def handle_photo(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "🔍 Boyahane fişi okunuyor ve kartela ile akıllı eşleştiriliyor...")
        try:
            en_buyuk_foto = message.photo[-1]
            dosya_bilgi = bot.get_file(en_buyuk_foto.file_id)
            foto_bytes = bot.download_file(dosya_bilgi.file_path)

            okunan = fisi_yapay_zeka_ile_oku(foto_bytes)
            toplar = _sahte_barkod_temizle(okunan.get("toplar", []))
            gecerli_toplar = [t for t in toplar if sayi_temizle(t.get("metre", 0)) > 0]

            if not gecerli_toplar:
                bot.edit_message_text(
                    "⚠️ Fiş üzerinde okunabilir top/metre satırı bulunamadı. Daha net bir fotoğrafla tekrar deneyin.",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                )
                return

            boyahane = str(okunan.get("boyahane", "Fason Boyahane")).strip() or "Fason Boyahane"
            kumas = str(okunan.get("kumas_cinsi", "")).strip()
            b_kod = str(okunan.get("boyahane_renk_kodu", "")).strip()

            df_esl = _ws_to_df_bot(ws_eslestirme, ESLESTIRME_KOLONLARI)
            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)

            renk_no = ""
            esl_zaten_var = False
            akilli_oneri = False
            if not df_esl.empty and b_kod:
                esl = df_esl[
                    (df_esl["boyahane"].apply(lambda x: tr_kucuk(x) == tr_kucuk(boyahane)))
                    & (df_esl["boyahane_kodu"].apply(lambda x: tr_kucuk(x) == tr_kucuk(b_kod)))
                ]
                if not esl.empty:
                    renk_no = str(esl.iloc[0]["renk_no"]).strip()
                    esl_zaten_var = True

            # Kayıtlı eşleşme yoksa fişteki kumaş+renk kodundan akıllı kartela önerisi bul
            if not renk_no and (kumas or b_kod):
                adaylar = _akilli_kartela_adaylari_bul(f"{kumas} {b_kod}", df_krt, max_aday=1)
                if adaylar and adaylar[0][0] >= 0.65:
                    renk_no = adaylar[0][1]
                    akilli_oneri = True

            kartela_kalite = kumas
            kartela_renk_adi = ""
            kartela_var = False
            if renk_no and not df_krt.empty:
                k_row = df_krt[df_krt["renk_no"].astype(str).str.strip() == renk_no]
                if not k_row.empty:
                    kartela_var = True
                    kartela_kalite = str(k_row.iloc[0].get("kalite_ad", "")).strip() or kumas
                    kartela_renk_adi = str(k_row.iloc[0].get("renk_adi", "")).strip()

            islem_id = uuid.uuid4().hex[:10]
            islem_veri = {
                "tip": "fis_al",
                "boyahane": boyahane,
                "kumas": kumas,
                "b_kod": b_kod,
                "renk_no": renk_no,
                "kartela_kalite": kartela_kalite,
                "kartela_renk_adi": kartela_renk_adi,
                "toplar": gecerli_toplar,
                "ekleyen": f"Telegram ({message.from_user.first_name or 'Bot'})",
                "kartela_var": kartela_var,
                "esl_var": esl_zaten_var,
                "akilli_oneri": akilli_oneri,
            }
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[islem_id] = islem_veri

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem_veri)
            bot.edit_message_text(ozet, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)
        except Exception as e:
            bot.edit_message_text(f"❌ Fiş okunurken hata oluştu: `{e}`", chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.callback_query_handler(func=lambda call: True)
    def handle_callback(call):
        if call.from_user.id not in yetkili_idler:
            bot.answer_callback_query(call.id, "Yetkisiz işlem.")
            return

        data = call.data or ""
        if data.startswith("iptal_"):
            islem_id = data.replace("iptal_", "", 1)
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER.pop(islem_id, None)
                _KULLANICI_ADIM_BEKLEYEN.pop(call.from_user.id, None)
            bot.edit_message_text("❌ İşlem iptal edildi.", chat_id=call.message.chat.id, message_id=call.message.message_id)
            bot.answer_callback_query(call.id, "İptal edildi.")
            return

        if data.startswith("stoksorgu_"):
            r_no = data.replace("stoksorgu_", "", 1).strip()
            yanit, markup = _stok_ozeti_hesapla(r_no)
            bot.edit_message_text(yanit, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
            bot.answer_callback_query(call.id)
            return

        if data.startswith("svksec_"):
            parcalar = data.split("_", 2)
            if len(parcalar) < 3:
                return
            secim_id, secilen_r_no = parcalar[1], parcalar[2]
            with _ISLEM_KILIDI:
                secim_veri = _BEKLEYEN_ISLEMLER.pop(secim_id, None)
            if not secim_veri:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return
            _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(
                secim_veri["firma"],
                secilen_r_no,
                secim_veri["adet"],
                secim_veri["ambar"],
                zorunlu_renk_no=secilen_r_no,
            )
            bot.edit_message_text(mesaj_metni, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
            bot.answer_callback_query(call.id)
            return

        if data.startswith("renksec_"):
            islem_id = data.replace("renksec_", "", 1)
            with _ISLEM_KILIDI:
                islem = _BEKLEYEN_ISLEMLER.get(islem_id)
            if not islem:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return

            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)
            if df_krt.empty:
                bot.answer_callback_query(call.id, "Kayıtlı kartela yok, yeni kartela açın.")
                return

            hedef_k = _metin_normalize_tr(islem.get("kumas", ""))
            df_krt["renk_no"] = df_krt["renk_no"].astype(str).str.strip()
            df_krt = df_krt[df_krt["renk_no"] != ""].copy()
            df_krt["_onc"] = df_krt["kalite_ad"].astype(str).apply(
                lambda x: 0 if (hedef_k and hedef_k in _metin_normalize_tr(x)) else 1
            )
            df_krt = df_krt.sort_values(by=["_onc", "kalite_ad", "renk_no"]).head(18)

            markup = types.InlineKeyboardMarkup()
            for _, kr in df_krt.iterrows():
                r_no = str(kr["renk_no"]).strip()
                k_ad = str(kr.get("kalite_ad", "")).strip()
                r_ad = str(kr.get("renk_adi", "")).strip()
                btn_lbl = f"{r_no} • {k_ad} {r_ad}".strip()[:48]
                markup.row(types.InlineKeyboardButton(btn_lbl, callback_data=f"secili_{islem_id}_{r_no}"))
            markup.row(
                types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{islem_id}"),
                types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
            )
            bot.edit_message_text(
                f"🎨 *{islem['boyahane']} (`{islem.get('b_kod') or '-'}`)* için kartela rengi seçin:\n_(Listede yoksa Yeni Kartela Aç'a basın)_",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=markup,
            )
            bot.answer_callback_query(call.id)
            return

        if data.startswith("secili_"):
            parcalar = data.split("_", 2)
            if len(parcalar) < 3:
                return
            islem_id, secilen_r_no = parcalar[1], parcalar[2]
            with _ISLEM_KILIDI:
                islem = _BEKLEYEN_ISLEMLER.get(islem_id)
            if not islem:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return

            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)
            k_row = df_krt[df_krt["renk_no"].astype(str).str.strip() == secilen_r_no]
            islem["renk_no"] = secilen_r_no
            islem["kartela_var"] = not k_row.empty
            islem["esl_var"] = False
            islem["akilli_oneri"] = False
            if not k_row.empty:
                islem["kartela_kalite"] = str(k_row.iloc[0].get("kalite_ad", "")).strip() or islem.get("kumas", "")
                islem["kartela_renk_adi"] = str(k_row.iloc[0].get("renk_adi", "")).strip()

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem)
            bot.edit_message_text(ozet, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
            bot.answer_callback_query(call.id, f"{secilen_r_no} seçildi")
            return

        if data.startswith("yenirenk_"):
            islem_id = data.replace("yenirenk_", "", 1)
            with _ISLEM_KILIDI:
                islem = _BEKLEYEN_ISLEMLER.get(islem_id)
                if islem:
                    _KULLANICI_ADIM_BEKLEYEN[call.from_user.id] = {
                        "islem_id": islem_id,
                        "chat_id": call.message.chat.id,
                        "message_id": call.message.message_id,
                    }
            if not islem:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return

            ornek_kumas = islem.get("kumas") or "Süper Tafta"
            bot.send_message(
                call.message.chat.id,
                f"➕ *Yeni Kartela Rengi Ekle*\n"
                f"Lütfen yeni kartela bilgilerini şu formatta mesaj olarak yazın:\n"
                f"`Renk No | Kalite Adı | Renk Adı`\n\n"
                f"Örnek:\n`5321 | {ornek_kumas} | Siyah`",
            )
            bot.answer_callback_query(call.id)
            return

        if data.startswith("onay_"):
            islem_id = data.replace("onay_", "", 1)
            with _ISLEM_KILIDI:
                islem = _BEKLEYEN_ISLEMLER.pop(islem_id, None)

            if not islem:
                bot.answer_callback_query(call.id, "Bu işlemin süresi dolmuş veya zaten tamamlanmış.")
                return

            bot.answer_callback_query(call.id, "İşleniyor...")

            if islem["tip"] == "fis_al":
                try:
                    if not islem.get("renk_no"):
                        bot.edit_message_text("⚠️ Renk No seçilmeden kayıt yapılamaz.", chat_id=call.message.chat.id, message_id=call.message.message_id)
                        return

                    toplar_baslik_kontrol()
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    if not islem["kartela_var"]:
                        ws_kartela.append_row(
                            [islem["renk_no"], islem.get("kartela_kalite") or islem.get("kumas", ""), islem.get("kartela_renk_adi", ""), ""],
                            value_input_option="USER_ENTERED",
                        )
                    if not islem["esl_var"] and islem.get("b_kod"):
                        ws_eslestirme.append_row(
                            [islem["boyahane"], islem["b_kod"], islem["renk_no"]],
                            value_input_option="USER_ENTERED",
                        )

                    mevcut_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI)
                    son_id = int(pd.to_numeric(mevcut_toplar["id"], errors="coerce").max()) if not mevcut_toplar.empty else 0
                    zaman = simdi_damga()
                    yeni_satirlar = []
                    toplam_mt = 0.0

                    for t in islem["toplar"]:
                        mt_v = sayi_temizle(t.get("metre", 0))
                        kg_v = sayi_temizle(t.get("kg", 0))
                        brk_v = barkod_temizle(t.get("barkod", ""))
                        if mt_v > 0:
                            son_id += 1
                            toplam_mt += mt_v
                            yeni_satirlar.append([
                                son_id, islem["renk_no"], islem["boyahane"], islem["b_kod"],
                                tr_sayi_yaz(mt_v), tr_sayi_yaz(kg_v), "Depoda", brk_v,
                                islem["ekleyen"], zaman, "", "",
                            ])

                    ws_toplar.append_rows(yeni_satirlar, value_input_option="USER_ENTERED")
                    kalite_goster = islem.get("kartela_kalite") or islem.get("kumas", "")
                    bot.edit_message_text(
                        f"✅ *Stoğa Kaydedildi!*\n"
                        f"• *Kartela:* `{islem['renk_no']}` — {kalite_goster} {islem.get('kartela_renk_adi', '')}\n"
                        f"• *Eklenen:* *{len(yeni_satirlar)} Top* • *{toplam_mt:.2f} mt*",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Kayıt hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "sevkiyat":
                try:
                    sevkiyat_baslik_kontrol()
                    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI)
                    son_svk_id = int(pd.to_numeric(df_svk["id"], errors="coerce").max()) if not df_svk.empty else 0
                    tum_idler = ws_toplar.col_values(1)

                    tarih = time.strftime("%d.%m.%Y")
                    zaman = simdi_damga()
                    svk_rows = []
                    pdf_satirlari = []
                    hucreler = []

                    for s in islem["satirlar"]:
                        tid_str = str(s["id"]).strip()
                        if tid_str in tum_idler:
                            satir_no = tum_idler.index(tid_str) + 1
                            hucreler.append(gspread.Cell(satir_no, 7, "Sevk Edildi"))

                        son_svk_id += 1
                        mt_v = float(s["metre_num"])
                        kg_v = float(s["kg_num"])
                        svk_rows.append([
                            son_svk_id, islem["fis_no"], tarih, islem["firma"], str(s["renk_no"]),
                            tr_sayi_yaz(mt_v), tr_sayi_yaz(kg_v),
                            int(tid_str) if tid_str.isdigit() else tid_str,
                            f"Telegram ({call.from_user.first_name or 'Bot'})", zaman,
                        ])
                        pdf_satirlari.append({
                            "Barkod": barkod_temizle(s.get("barkod", "")),
                            "Kalite Adı": str(s.get("kalite_ad", "")),
                            "Renk No": str(s.get("renk_no", "")),
                            "Renk Adı": str(s.get("renk_adi", "")),
                            "Metre (mt)": mt_v,
                            "Kilo (kg)": kg_v,
                        })

                    if hucreler:
                        ws_toplar.update_cells(hucreler, value_input_option="USER_ENTERED")
                    ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")

                    ceki_df = pd.DataFrame(pdf_satirlari)
                    pdf_bytes = pdf_olustur(ceki_df, islem["fis_no"], islem["firma"], tarih)
                    guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in islem["firma"]]).strip()
                    dosya_adi = f"Ceki_Listesi_{islem['fis_no']}_{guvenli_f}.pdf"

                    toplam_mt = float(ceki_df["Metre (mt)"].sum())
                    toplam_kg = float(ceki_df["Kilo (kg)"].sum())

                    mail_ok, mail_not = ceki_listesi_otomatik_mail_gonder(
                        musteri_eposta=islem["musteri_eposta"],
                        firma_adi=islem["firma"],
                        fis_no=islem["fis_no"],
                        tarih=tarih,
                        top_sayisi=len(ceki_df),
                        toplam_mt=toplam_mt,
                        toplam_kg=toplam_kg,
                        pdf_bytes=pdf_bytes,
                        dosya_adi=dosya_adi,
                        ambar_adi=islem["ambar"],
                    )

                    bot.edit_message_text(
                        f"✅ *Sevkiyat Tamamlandı!*\n"
                        f"• *Müşteri:* {islem['firma']}\n"
                        f"• *Fiş No:* `{islem['fis_no']}`\n"
                        f"• *Miktar:* *{len(ceki_df)} Top* • *{toplam_mt:.2f} mt*\n"
                        f"• *E-Posta:* {mail_not}",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                    )
                    bot.send_document(
                        chat_id=call.message.chat.id,
                        document=(dosya_adi, pdf_bytes),
                        caption=f"📄 {islem['firma']} — Çeki Listesi (Fiş #{islem['fis_no']})",
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Sevkiyat hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

    @bot.message_handler(func=lambda message: True, content_types=["text"])
    def handle_text(message):
        if not yetkili_mi(message):
            return
        metin = (message.text or "").strip()
        if not metin:
            return

        with _ISLEM_KILIDI:
            bekleyen_adim = _KULLANICI_ADIM_BEKLEYEN.get(message.from_user.id)

        if bekleyen_adim:
            parcalar = [p.strip() for p in metin.split("|")]
            if len(parcalar) < 2 or not parcalar[0] or not parcalar[1]:
                bot.reply_to(
                    message,
                    "⚠️ Lütfen bilgileri şu formatta yazın:\n`Renk No | Kalite Adı | Renk Adı`\nÖrn: `5321 | Süper Tafta | Siyah`",
                )
                return

            yeni_r_no = parcalar[0]
            yeni_k_ad = parcalar[1]
            yeni_r_ad = parcalar[2] if len(parcalar) >= 3 else ""

            with _ISLEM_KILIDI:
                _KULLANICI_ADIM_BEKLEYEN.pop(message.from_user.id, None)
                islem_id = bekleyen_adim["islem_id"]
                islem = _BEKLEYEN_ISLEMLER.get(islem_id)

            if not islem:
                bot.reply_to(message, "⚠️ Fiş işleminin süresi dolmuş, lütfen fotoğrafı tekrar gönderin.")
                return

            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)
            zaten_var = (not df_krt.empty and yeni_r_no in df_krt["renk_no"].astype(str).str.strip().values)

            islem["renk_no"] = yeni_r_no
            islem["kartela_kalite"] = yeni_k_ad
            islem["kartela_renk_adi"] = yeni_r_ad
            islem["kartela_var"] = zaten_var
            islem["esl_var"] = False
            islem["akilli_oneri"] = False

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem)
            bot.send_message(message.chat.id, ozet, reply_markup=markup)
            return

        # Cümle içinde sevkiyat niyeti geçiyorsa doğal dille sevkiyat hazırlığına yönlendir
        norm_m = _metin_normalize_tr(metin)
        sevk_tetikleyiciler = ("gonder", "sevk", "ayir", "cikar", "cikis yap", "yolla")
        if any(t in norm_m for t in sevk_tetikleyiciler) and any(ch.isdigit() for ch in norm_m):
            bekle = bot.reply_to(message, "🧠 Sevkiyat talebi algılandı, akıllı eşleştirme yapılıyor...")
            try:
                cozum, hata = _gemini_ile_komut_coz(metin_komut=metin)
                if not hata and cozum and str(cozum.get("niyet", "")).lower() == "sevkiyat":
                    _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(
                        str(cozum.get("firma", "")).strip(),
                        str(cozum.get("renk_veya_kalite", "")).strip(),
                        int(cozum.get("adet") or 0),
                        str(cozum.get("ambar", "")).strip(),
                    )
                    bot.edit_message_text(mesaj_metni, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)
                    return
            except Exception:
                pass
            yanit, markup = _stok_ozeti_hesapla(metin)
            bot.edit_message_text(yanit, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)
            return

        bekle = bot.reply_to(message, "🔍 Akıllı stok araması yapılıyor...")
        yanit, markup = _stok_ozeti_hesapla(metin)
        bot.edit_message_text(yanit, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)

    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25, skip_pending=True)
        except Exception:
            time.sleep(5)


@st.cache_resource
def telegram_botunu_baslat():
    token = _secrets_den_deger_bul(["TELEGRAM_BOT_TOKEN", "bot_token", "telegram_token"])
    yetkililer = _yetkili_idler_getir()
    if not token or not yetkililer:
        return False

    t = threading.Thread(
        target=_bot_dongusu_calistir,
        args=(token, yetkililer),
        daemon=True,
        name="HaccarTelegramBotThread",
    )
    t.start()
    return True
