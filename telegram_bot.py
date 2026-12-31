import threading
import time
import uuid
import json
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


def _sesli_komutu_coz(ses_bytes, mime_tipi="audio/ogg"):
    """Ses kaydını Gemini ile yazıya döker ve niyeti (stok / sevkiyat) ayrıştırır."""
    api_key = _secrets_den_deger_bul(["GEMINI_API_KEY", "GOOGLE_API_KEY", "gemini_api_key"])
    if not api_key:
        return None, "⚠️ Secrets kasasında `GEMINI_API_KEY` bulunamadı."

    prompt = (
        "Bu Türkçe ses kaydı bir tekstil firmasının stok ve sevkiyat botuna gönderildi.\n"
        "Sesi dikkatlice dinle ve yalnızca aşağıdaki JSON formatında yanıt ver (başka metin yazma):\n"
        "{\n"
        '  "transkript": "kullanıcının söylediklerinin birebir Türkçe metni",\n'
        '  "niyet": "stok" veya "sevkiyat",\n'
        '  "arama": "stok sorgusuysa aranacak kumaş kalitesi, renk kodu veya renk adı (tüm stok isteniyorsa boş string)",\n'
        '  "firma": "sevkiyatsa müşteri/firma adı",\n'
        '  "renk_veya_kalite": "sevkiyatsa renk kodu veya kumaş adı",\n'
        '  "adet": 0,\n'
        '  "ambar": "sevkiyatsa ambar/nakliyeci adı (yoksa boş string)"\n'
        "}"
    )

    aday_modeller = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash-lite"]
    ham_cevap = ""
    son_hata = None

    for model_adi in aday_modeller:
        try:
            try:
                from google import genai
                from google.genai import types as gtypes
                client = genai.Client(api_key=api_key)
                resp = client.models.generate_content(
                    model=model_adi,
                    contents=[
                        prompt,
                        gtypes.Part.from_bytes(data=ses_bytes, mime_type=mime_tipi),
                    ],
                )
                ham_cevap = resp.text or ""
            except ImportError:
                import google.generativeai as genai_old
                genai_old.configure(api_key=api_key)
                model = genai_old.GenerativeModel(model_adi)
                resp = model.generate_content([
                    prompt,
                    {"mime_type": mime_tipi, "data": ses_bytes},
                ])
                ham_cevap = resp.text or ""

            if ham_cevap.strip():
                break
        except Exception as e:
            son_hata = e
            continue

    if not ham_cevap.strip():
        raise RuntimeError(f"Ses modeli yanıt vermedi: {son_hata}")

    temiz = ham_cevap.strip()
    if "```" in temiz:
        parcalar = temiz.split("```")
        for p in parcalar:
            p_s = p.strip()
            if p_s.startswith("json"):
                p_s = p_s[4:].strip()
            if p_s.startswith("{") and p_s.endswith("}"):
                temiz = p_s
                break

    veri = json.loads(temiz)
    return veri, None


def _stok_ozeti_hesapla(arama_metni=""):
    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI)
    df_kartela = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)

    if df_toplar.empty:
        return "📦 Depoda hiç kayıtlı top bulunmuyor."

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return "📦 Şu anda depoda hazır stok bulunmuyor."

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

    q = tr_kucuk(arama_metni.strip())
    if q and q not in ("tumu", "tümü", "hepsi", "ozet", "özet", "stok", "stoklar"):
        kelimeler = [k for k in q.split() if k not in ("ne", "kadar", "var", "kaç", "top", "metre", "stok", "durumu")]
        for k in kelimeler:
            maske = (
                dep["kalite_ad"].apply(lambda x: k in tr_kucuk(x))
                | dep["renk_no"].apply(lambda x: k in tr_kucuk(x))
                | dep["renk_adi"].apply(lambda x: k in tr_kucuk(x))
                | dep["raf_no"].apply(lambda x: k in tr_kucuk(x))
            )
            dep = dep[maske]

    if dep.empty:
        return f"🔍 *'{arama_metni}'* aramasına uygun depoda stok bulunamadı."

    grp = dep.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False).agg(
        top_sayisi=("id", "count"),
        toplam_mt=("metre_num", "sum"),
        toplam_kg=("kg_num", "sum"),
    ).sort_values(by=["kalite_ad", "renk_no"])

    toplam_top = int(grp["top_sayisi"].sum())
    genel_mt = float(grp["toplam_mt"].sum())

    baslik = f"📦 *ANLIK DEPO STOĞU* ({arama_metni.strip() or 'Tümü'})\n"
    baslik += f"Toplam: *{toplam_top} Top* • *{genel_mt:,.2f} mt*\n"
    baslik += "────────────────────\n"

    satirlar = []
    for _, r in grp.head(35).iterrows():
        renk_etiket = f"{r['renk_no']} {r['renk_adi']}".strip()
        satirlar.append(
            f"• *{r['kalite_ad']}* — `{renk_etiket}`: *{int(r['top_sayisi'])} Top* ({float(r['toplam_mt']):,.2f} mt)"
        )

    if len(grp) > 35:
        satirlar.append(f"\n_...ve {len(grp) - 35} renk daha (daraltmak için kalite veya renk yazın)_")

    return baslik + "\n".join(satirlar)


def _sevkiyat_hazirla(komut_metni):
    parcalar = [p.strip() for p in komut_metni.split("|")]
    if len(parcalar) < 3:
        return None, (
            "⚠️ Eksik bilgi. Şu formatta yazın veya sesli söyleyin:\n"
            "`/sevk Müşteri Adı | Renk No veya Kalite | Top Adedi | Ambar (opsiyonel)`\n\n"
            "Örnek:\n`/sevk İpekyol | 5321 | 3 | Bursa Anadolu Ambarı`"
        )

    firma_aranan = parcalar[0]
    renk_veya_kalite = parcalar[1]
    try:
        istenen_adet = int(float(parcalar[2].replace(",", ".")))
    except ValueError:
        return None, "⚠️ Top adedi sayı olmalıdır (Örn: `3`)."
    ambar_adi = parcalar[3] if len(parcalar) >= 4 else ""

    if istenen_adet <= 0:
        return None, "⚠️ En az 1 top seçmelisiniz."

    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI)
    df_kartela = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI)
    df_musteriler = _ws_to_df_bot(ws_musteriler, MUSTERI_KOLONLARI)
    df_sevkiyat = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI)

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return None, "📦 Depoda sevk edilecek top kalmadı."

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

    q = tr_kucuk(renk_veya_kalite)
    tam_renk = dep[dep["renk_no"].apply(lambda x: tr_kucuk(x) == q)]
    if not tam_renk.empty:
        aday_toplar = tam_renk
    else:
        kelimeler = [k for k in q.split() if k]
        aday_toplar = dep.copy()
        for k in kelimeler:
            aday_toplar = aday_toplar[
                aday_toplar["renk_no"].apply(lambda x: k in tr_kucuk(x))
                | aday_toplar["kalite_ad"].apply(lambda x: k in tr_kucuk(x))
                | aday_toplar["renk_adi"].apply(lambda x: k in tr_kucuk(x))
            ]

    if aday_toplar.empty:
        return None, f"❌ Depoda *'{renk_veya_kalite}'* ile eşleşen top bulunamadı."

    aday_toplar["id_num"] = pd.to_numeric(aday_toplar["id"], errors="coerce").fillna(0).astype(int)
    aday_toplar = aday_toplar.sort_values(by="id_num")

    if len(aday_toplar) < istenen_adet:
        return None, (
            f"⚠️ Depoda bu kriterde sadece *{len(aday_toplar)} Top* var "
            f"(siz *{istenen_adet} Top* istediniz)."
        )

    secilen_df = aday_toplar.head(istenen_adet).copy()

    gercek_firma = firma_aranan
    musteri_eposta = ""
    if not df_musteriler.empty and "firma_adi" in df_musteriler.columns:
        qf = tr_kucuk(firma_aranan)
        eslesen_m = df_musteriler[df_musteriler["firma_adi"].astype(str).apply(lambda x: qf in tr_kucuk(x))]
        if not eslesen_m.empty:
            gercek_firma = str(eslesen_m.iloc[0]["firma_adi"]).strip()
            musteri_eposta = str(eslesen_m.iloc[0].get("eposta", "")).strip()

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

    detay_satirlar = [
        f"• Top #{r['id']} — {r['kalite_ad']} ({r['renk_no']}) • *{float(r['metre_num']):.2f} mt*"
        for _, r in secilen_df.iterrows()
    ]
    ozet = (
        f"🚚 *SEVKİYAT HAZIRLIĞI (ONAY BEKLİYOR)*\n"
        f"• *Müşteri:* {gercek_firma}\n"
        f"• *Fiş No:* `{fis_no}`\n"
        f"• *Ambar:* {ambar_adi or '-'}\n"
        f"• *Toplam:* *{len(secilen_df)} Top* • *{toplam_mt:.2f} mt* • *{toplam_kg:.2f} kg*\n\n"
        + "\n".join(detay_satirlar)
    )
    return islem_id, ozet


def _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem):
    toplam_mt = sum(sayi_temizle(t.get("metre", 0)) for t in islem["toplar"])
    toplam_kg = sum(sayi_temizle(t.get("kg", 0)) for t in islem["toplar"])

    markup = types.InlineKeyboardMarkup()
    if islem.get("renk_no"):
        renk_etiket = f"{islem['renk_no']} — {islem.get('kartela_kalite', islem.get('kumas', ''))} {islem.get('kartela_renk_adi', '')}".strip()
        durum_satiri = f"✅ *Eşleşen Kartela:* `{renk_etiket}`"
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
            "🧵 *Haccar Tekstil Stok & Sevkiyat Botu*\n\n"
            "🎙️ *Sesli Komut:*\n"
            "Mikrofona basıp konuşun: _\"Süper Tafta 5321 siyah ne kadar var?\"_ veya _\"İpekyol'a 5321'den 3 top ayır, Bursa Ambar\"_\n\n"
            "1️⃣ *Yazılı Stok Sorgulama:*\n"
            "Kalite adı veya renk kodu yazın (Örn: `Süper Tafta`, `5321` veya `/stok`).\n\n"
            "2️⃣ *Boyahane Fişi Girişi:*\n"
            "Fiş fotoğrafını gönderin; renk eşleşmesini onaylayın veya yeni kartela rengi ekleyin.\n\n"
            "3️⃣ *Sevkiyat Hazırlama & PDF:*\n"
            "`/sevk Müşteri Adı | Renk No | Top Adedi | Ambar`"
        )
        bot.reply_to(message, yardim)

    @bot.message_handler(commands=["stok"])
    def cmd_stok(message):
        if not yetkili_mi(message):
            return
        aranan = message.text.replace("/stok", "", 1).strip()
        bekle = bot.reply_to(message, "⏳ Canlı depo stoğu kontrol ediliyor...")
        yanit = _stok_ozeti_hesapla(aranan)
        bot.edit_message_text(yanit, chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.message_handler(commands=["sevk"])
    def cmd_sevk(message):
        if not yetkili_mi(message):
            return
        icerik = message.text.replace("/sevk", "", 1).strip()
        bekle = bot.reply_to(message, "⏳ Depodaki uygun toplar hazırlanıyor...")
        islem_id, mesaj_metni = _sevkiyat_hazirla(icerik)
        if not islem_id:
            bot.edit_message_text(mesaj_metni, chat_id=message.chat.id, message_id=bekle.message_id)
            return

        markup = types.InlineKeyboardMarkup()
        markup.row(
            types.InlineKeyboardButton("✅ Sevkiyatı Onayla & PDF Gönder", callback_data=f"onay_{islem_id}"),
            types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
        )
        bot.edit_message_text(
            mesaj_metni,
            chat_id=message.chat.id,
            message_id=bekle.message_id,
            reply_markup=markup,
        )

    @bot.message_handler(content_types=["voice", "audio"])
    def handle_voice(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "🎙️ Sesli mesaj dinleniyor...")
        try:
            ses_obj = message.voice if message.voice else message.audio
            dosya_bilgi = bot.get_file(ses_obj.file_id)
            ses_bytes = bot.download_file(dosya_bilgi.file_path)
            mime = getattr(ses_obj, "mime_type", None) or "audio/ogg"

            cozum, hata = _sesli_komutu_coz(ses_bytes, mime_tipi=mime)
            if hata or not cozum:
                bot.edit_message_text(
                    hata or "⚠️ Ses anlaşılamadı.",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                )
                return

            transkript = str(cozum.get("transkript", "")).strip()
            niyet = str(cozum.get("niyet", "stok")).strip().lower()

            if niyet == "sevkiyat":
                firma = str(cozum.get("firma", "")).strip()
                renk_k = str(cozum.get("renk_veya_kalite", "")).strip()
                adet = int(cozum.get("adet") or 0)
                ambar = str(cozum.get("ambar", "")).strip()

                if not firma or not renk_k or adet <= 0:
                    bot.edit_message_text(
                        f"🗣️ _\"{transkript}\"_\n\n"
                        "⚠️ Sevkiyat için müşteri adı, kumaş/renk ve top adedini net söyleyin (Örn: _\"İpekyol'a 5321'den 3 top ayır\"_).",
                        chat_id=message.chat.id,
                        message_id=bekle.message_id,
                    )
                    return

                komut_str = f"{firma} | {renk_k} | {adet} | {ambar}"
                islem_id, mesaj_metni = _sevkiyat_hazirla(komut_str)
                if not islem_id:
                    bot.edit_message_text(
                        f"🗣️ _\"{transkript}\"_\n\n{mesaj_metni}",
                        chat_id=message.chat.id,
                        message_id=bekle.message_id,
                    )
                    return

                markup = types.InlineKeyboardMarkup()
                markup.row(
                    types.InlineKeyboardButton("✅ Sevkiyatı Onayla & PDF Gönder", callback_data=f"onay_{islem_id}"),
                    types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
                )
                bot.edit_message_text(
                    f"🗣️ _\"{transkript}\"_\n\n{mesaj_metni}",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                    reply_markup=markup,
                )
            else:
                aranan = str(cozum.get("arama", "")).strip() or transkript
                stok_yanit = _stok_ozeti_hesapla(aranan)
                bot.edit_message_text(
                    f"🗣️ _\"{transkript}\"_\n\n{stok_yanit}",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                )
        except Exception as e:
            bot.edit_message_text(
                f"❌ Sesli komut işlenemedi: `{e}`",
                chat_id=message.chat.id,
                message_id=bekle.message_id,
            )

    @bot.message_handler(content_types=["photo"])
    def handle_photo(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "🔍 Boyahane fişi yapay zeka ile okunuyor, lütfen bekleyin...")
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
            if not df_esl.empty and b_kod:
                esl = df_esl[
                    (df_esl["boyahane"].apply(lambda x: tr_kucuk(x) == tr_kucuk(boyahane)))
                    & (df_esl["boyahane_kodu"].apply(lambda x: tr_kucuk(x) == tr_kucuk(b_kod)))
                ]
                if not esl.empty:
                    renk_no = str(esl.iloc[0]["renk_no"]).strip()
                    esl_zaten_var = True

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
            }
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[islem_id] = islem_veri

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem_veri)
            bot.edit_message_text(
                ozet,
                chat_id=message.chat.id,
                message_id=bekle.message_id,
                reply_markup=markup,
            )
        except Exception as e:
            bot.edit_message_text(
                f"❌ Fiş okunurken hata oluştu: `{e}`",
                chat_id=message.chat.id,
                message_id=bekle.message_id,
            )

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
            bot.edit_message_text(
                "❌ İşlem iptal edildi.",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
            )
            bot.answer_callback_query(call.id, "İptal edildi.")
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

            hedef_k = tr_kucuk(islem.get("kumas", ""))
            df_krt["renk_no"] = df_krt["renk_no"].astype(str).str.strip()
            df_krt = df_krt[df_krt["renk_no"] != ""].copy()
            df_krt["_onc"] = df_krt["kalite_ad"].astype(str).apply(
                lambda x: 0 if (hedef_k and hedef_k in tr_kucuk(x)) else 1
            )
            df_krt = df_krt.sort_values(by=["_onc", "kalite_ad", "renk_no"]).head(18)

            markup = types.InlineKeyboardMarkup()
            for _, kr in df_krt.iterrows():
                r_no = str(kr["renk_no"]).strip()
                k_ad = str(kr.get("kalite_ad", "")).strip()
                r_ad = str(kr.get("renk_adi", "")).strip()
                btn_lbl = f"{r_no} • {k_ad} {r_ad}".strip()[:48]
                markup.row(
                    types.InlineKeyboardButton(btn_lbl, callback_data=f"secili_{islem_id}_{r_no}")
                )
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
            if not k_row.empty:
                islem["kartela_kalite"] = str(k_row.iloc[0].get("kalite_ad", "")).strip() or islem.get("kumas", "")
                islem["kartela_renk_adi"] = str(k_row.iloc[0].get("renk_adi", "")).strip()

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem)
            bot.edit_message_text(
                ozet,
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=markup,
            )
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
                        bot.edit_message_text(
                            "⚠️ Renk No seçilmeden kayıt yapılamaz.",
                            chat_id=call.message.chat.id,
                            message_id=call.message.message_id,
                        )
                        return

                    toplar_baslik_kontrol()
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    if not islem["kartela_var"]:
                        ws_kartela.append_row(
                            [
                                islem["renk_no"],
                                islem.get("kartela_kalite") or islem.get("kumas", ""),
                                islem.get("kartela_renk_adi", ""),
                                "",
                            ],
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
                                son_id,
                                islem["renk_no"],
                                islem["boyahane"],
                                islem["b_kod"],
                                tr_sayi_yaz(mt_v),
                                tr_sayi_yaz(kg_v),
                                "Depoda",
                                brk_v,
                                islem["ekleyen"],
                                zaman,
                                "",
                                "",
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
                    bot.edit_message_text(
                        f"❌ Kayıt hatası: `{e}`",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                    )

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
                            son_svk_id,
                            islem["fis_no"],
                            tarih,
                            islem["firma"],
                            str(s["renk_no"]),
                            tr_sayi_yaz(mt_v),
                            tr_sayi_yaz(kg_v),
                            int(tid_str) if tid_str.isdigit() else tid_str,
                            f"Telegram ({call.from_user.first_name or 'Bot'})",
                            zaman,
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
                    bot.edit_message_text(
                        f"❌ Sevkiyat hatası: `{e}`",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                    )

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

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem)
            bot.send_message(message.chat.id, ozet, reply_markup=markup)
            return

        bekle = bot.reply_to(message, "🔍 Stokta aranıyor...")
        yanit = _stok_ozeti_hesapla(metin)
        bot.edit_message_text(yanit, chat_id=message.chat.id, message_id=bekle.message_id)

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
