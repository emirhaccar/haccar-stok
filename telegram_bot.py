import io
import threading
import time
import uuid
import json
import difflib
import re
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
import gspread
import telebot
from telebot import types
from google import genai
from google.genai import types as gtypes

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
    sayi_temizle,
    tr_sayi_yaz,
    tr_kucuk,
    barkod_temizle,
    sonraki_fis_no_getir,
    metin_hucre_temizle,
)
from ai_ocr import fisi_yapay_zeka_ile_oku
from pdf_service import (
    pdf_olustur,
    sabit_logo_yol_getir,
    stok_katalog_gorseli_olustur,
)
from email_service import ceki_listesi_otomatik_mail_gonder

TR_SAAT = ZoneInfo("Europe/Istanbul")

_BEKLEYEN_ISLEMLER = {}
_GERI_AL_YEDEKLERI = {}
_SON_YEDEK_BY_USER = {}
_KULLANICI_ADIM_BEKLEYEN = {}
_AKTIF_SAYIM_OTURUMLARI = {}
_SOHBET_GECMISI = {}
_VERI_CACHE = {}
_CACHE_TTL_SN = 300.0
_ISLEM_KILIDI = threading.Lock()
_HAFIZA_WS_CACHE = None


def _tr_simdi():
    """Türkiye yerel saatini (Europe/Istanbul - UTC+3) döndürür."""
    return datetime.now(TR_SAAT)


def _tr_damga():
    """Türkiye yerel saatine göre standart tarih-saat damgası üretir."""
    return _tr_simdi().strftime("%d.%m.%Y %H:%M")


def _tr_buyuk(metin):
    """Türkçe karakter kurallarına uygun tam büyük harf (CAPS LOCK) dönüşümü."""
    s = str(metin or "").strip()
    if not s:
        return ""
    return s.replace("i", "İ").replace("ı", "I").upper()


def _cache_temizle(anahtar=None):
    with _ISLEM_KILIDI:
        if anahtar:
            _VERI_CACHE.pop(anahtar, None)
        else:
            _VERI_CACHE.clear()


def _yedek_al(user_id, aciklama, ws_listesi):
    """İşlem öncesinde etkilenebilecek Google Sheets sayfalarının tam anlık yedeğini alır."""
    ws_harita = {
        "toplar": ws_toplar,
        "sevkiyat": ws_sevkiyat,
        "kartela": ws_kartela,
        "eslestirme": ws_eslestirme,
        "musteriler": ws_musteriler,
    }
    tablolar = {}
    for ad in ws_listesi:
        ws = ws_harita.get(ad)
        if ws is None:
            continue
        try:
            tablolar[ad] = ws.get_all_values()
        except Exception:
            pass

    if not tablolar:
        return None

    yedek_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _GERI_AL_YEDEKLERI[yedek_id] = {
            "user_id": user_id,
            "aciklama": aciklama,
            "zaman": _tr_damga(),
            "tablolar": tablolar,
        }
        _SON_YEDEK_BY_USER[user_id] = yedek_id
        if len(_GERI_AL_YEDEKLERI) > 30:
            en_eski = next(iter(_GERI_AL_YEDEKLERI))
            _GERI_AL_YEDEKLERI.pop(en_eski, None)
    return yedek_id


def _geri_al_butonu_ekle(yedek_id, mevcut_markup=None):
    if not yedek_id:
        return mevcut_markup
    markup = mevcut_markup if mevcut_markup is not None else types.InlineKeyboardMarkup()
    markup.row(types.InlineKeyboardButton("↩️ Son İşlemi Geri Al", callback_data=f"gerial_{yedek_id}"))
    return markup


def _yedekten_geri_yukle(yedek_id=None, user_id=None):
    with _ISLEM_KILIDI:
        if not yedek_id and user_id is not None:
            yedek_id = _SON_YEDEK_BY_USER.get(user_id)
        kayit = _GERI_AL_YEDEKLERI.pop(yedek_id, None) if yedek_id else None
        if kayit and _SON_YEDEK_BY_USER.get(kayit["user_id"]) == yedek_id:
            _SON_YEDEK_BY_USER.pop(kayit["user_id"], None)

    if not kayit:
        return "⚠️ Geri alınacak aktif bir işlem yedeği bulunamadı (veya zaten geri alındı)."

    ws_harita = {
        "toplar": ws_toplar,
        "sevkiyat": ws_sevkiyat,
        "kartela": ws_kartela,
        "eslestirme": ws_eslestirme,
        "musteriler": ws_musteriler,
    }
    try:
        for ad, satirlar in kayit["tablolar"].items():
            ws = ws_harita.get(ad)
            if ws is None:
                continue
            ws.clear()
            if satirlar:
                ws.update("A1", satirlar, value_input_option="USER_ENTERED")
        _cache_temizle()
        return (
            f"↩️ *İşlem Tek Seferde Geri Alındı!*\n"
            f"• *Geri Alınan:* {kayit['aciklama']}\n"
            f"• *Durum:* Veritabanı ({', '.join(kayit['tablolar'].keys())}) işlem öncesi haline döndürüldü."
        )
    except Exception as e:
        return f"❌ Geri alma sırasında hata oluştu: `{e}`"


def _hafiza_ws_getir():
    global _HAFIZA_WS_CACHE
    if _HAFIZA_WS_CACHE is not None:
        return _HAFIZA_WS_CACHE
    try:
        sh = ws_toplar.spreadsheet
        try:
            ws = sh.worksheet("bot_hafiza")
        except Exception:
            ws = sh.add_worksheet(title="bot_hafiza", rows=200, cols=4)
            ws.append_row(["tarih", "kategori", "kural_notu", "ekleyen"], value_input_option="USER_ENTERED")
        _HAFIZA_WS_CACHE = ws
        return ws
    except Exception:
        return None


def _kalici_hafiza_notlarini_getir(taze=False):
    ws = _hafiza_ws_getir()
    if ws is None:
        return []
    df = _ws_to_df_bot(ws, ["tarih", "kategori", "kural_notu", "ekleyen"], cache_key="bot_hafiza", taze=taze)
    if df.empty:
        return []
    notlar = []
    for _, r in df.tail(40).iterrows():
        n = str(r.get("kural_notu", "")).strip()
        kat = str(r.get("kategori", "")).strip()
        if n and _metin_normalize_tr(n) != "kural notu":
            notlar.append(f"[{kat or 'Genel'}] {n}")
    return notlar


def _kalici_hafiza_ekle(kural_notu, kategori="İşletme Jargonu", ekleyen="Emir"):
    temiz = str(kural_notu or "").strip()
    if not temiz:
        return "⚠️ Kaydedilecek bir kural veya not belirtilmedi."
    ws = _hafiza_ws_getir()
    if ws is None:
        return "⚠️ Hafıza sekmesine erişilemedi."
    mevcut = _kalici_hafiza_notlarini_getir(taze=True)
    if any(_metin_normalize_tr(temiz) in _metin_normalize_tr(m) for m in mevcut):
        return f"ℹ️ Bu bilgi zaten hafızamda kayıtlı: _{temiz}_"
    ws.append_row(
        [_tr_damga(), metin_hucre_temizle(kategori or "Genel"), metin_hucre_temizle(temiz), ekleyen],
        value_input_option="USER_ENTERED",
    )
    _cache_temizle("bot_hafiza")
    return f"🧠 *Hafızaya Kaydedildi:* _{temiz}_"


def _sohbet_gecmisi_ekle(user_id, rol, icerik):
    metin = str(icerik or "").strip()
    if not metin:
        return
    if len(metin) > 400:
        metin = metin[:400] + "..."
    with _ISLEM_KILIDI:
        gecmis = _SOHBET_GECMISI.setdefault(user_id, [])
        gecmis.append(f"{rol}: {metin}")
        if len(gecmis) > 8:
            _SOHBET_GECMISI[user_id] = gecmis[-8:]


def _ws_to_df_bot(ws, beklenen_kolonlar, cache_key=None, taze=False):
    simdi = time.time()
    if cache_key and not taze:
        with _ISLEM_KILIDI:
            kayit = _VERI_CACHE.get(cache_key)
            if kayit and (simdi - kayit[0]) < _CACHE_TTL_SN:
                return kayit[1].copy()

    kayitlar = ws.get_all_values()
    if not kayitlar:
        df = pd.DataFrame(columns=beklenen_kolonlar)
    else:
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

    if cache_key:
        with _ISLEM_KILIDI:
            _VERI_CACHE[cache_key] = (simdi, df.copy())
    return df


def _svk_firma_kolonu_bul(df_svk):
    for aday in ["firma", "firma_adi", "musteri", "musteri_adi"]:
        if aday in df_svk.columns:
            return aday
    return "firma" if "firma" in df_svk.columns else df_svk.columns[3]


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


def _metre_listesi_cikar(metin):
    temiz = str(metin or "").strip()
    if not temiz:
        return []
    temiz = re.sub(r"(\d+),(\d+)", r"\1.\2", temiz)
    parcalar = re.split(r"[\s,;/\n\t]+", temiz)
    metreler = []
    for p in parcalar:
        p_clean = re.sub(r"(mt|m|metre)$", "", p.strip().lower())
        if not p_clean:
            continue
        if re.fullmatch(r"\d+(\.\d+)?", p_clean):
            val = float(p_clean)
            if 0.5 <= val <= 500.0:
                metreler.append(round(val, 2))
        else:
            return []
    return metreler


def _sayim_oturumu_baslat(user_id, renk_no="", kalite_ad="", renk_adi="", renk_veya_kalite="", raf_no="", durum="Depoda"):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    toplar_baslik_kontrol()
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela", taze=True)

    hedef_r_no = _tr_buyuk(renk_no)
    k_ad = _tr_buyuk(kalite_ad)
    r_ad = _tr_buyuk(renk_adi)
    yeni_acildi = False

    if hedef_r_no and not df_krt.empty:
        esl = df_krt[df_krt["renk_no"].astype(str).str.strip().apply(_tr_buyuk) == hedef_r_no]
        if not esl.empty:
            k_ad = str(esl.iloc[0].get("kalite_ad", "")).strip() or k_ad
            r_ad = str(esl.iloc[0].get("renk_adi", "")).strip() or r_ad
        elif k_ad:
            ws_kartela.append_row(
                [metin_hucre_temizle(hedef_r_no), metin_hucre_temizle(k_ad), metin_hucre_temizle(r_ad), ""],
                value_input_option="USER_ENTERED",
            )
            _cache_temizle("kartela")
            yeni_acildi = True
        else:
            return (
                f"⚠️ `{hedef_r_no}` kartelada kayıtlı değil.\n"
                f"Yeni açarak sayım başlatmak için şu formatta yazın:\n"
                f"`sayım aç: {hedef_r_no} | KALİTE ADI | RENK ADI | RAF`"
            )
    elif not hedef_r_no:
        adaylar = _akilli_kartela_adaylari_bul(renk_veya_kalite or f"{k_ad} {r_ad}", df_krt, max_aday=1)
        if not adaylar:
            return (
                f"⚠️ *'{renk_veya_kalite or k_ad}'* kartelada bulunamadı.\n"
                f"Yeni kartela açıp sayım başlatmak için:\n"
                f"`sayım aç: RENKNO | KALİTE ADI | RENK ADI | RAF`"
            )
        _, hedef_r_no, k_ad, r_ad, _, _ = adaylar[0]

    mevcut_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
    son_id = int(pd.to_numeric(mevcut_toplar["id"], errors="coerce").max()) if not mevcut_toplar.empty else 0
    durum_temiz = "Hatalı" if str(durum).strip().lower().startswith("hat") else "Depoda"

    with _ISLEM_KILIDI:
        _AKTIF_SAYIM_OTURUMLARI[user_id] = {
            "renk_no": hedef_r_no,
            "kalite_ad": k_ad,
            "renk_adi": r_ad,
            "raf_no": _tr_buyuk(raf_no),
            "durum": durum_temiz,
            "son_id": son_id,
            "toplam_top": 0,
            "toplam_mt": 0.0,
            "son_parti": None,
        }

    yeni_not = " _(Yeni kartela açıldı)_" if yeni_acildi else ""
    return (
        f"🟢 *SERİ SAYIM MODU AÇILDI*{yeni_not}\n"
        f"• *Kartela:* `{hedef_r_no}` — *{k_ad} {r_ad}*\n"
        f"• *Raf / Havuz:* `{_tr_buyuk(raf_no) or '-'}` • *{durum_temiz}*\n"
        f"────────────────────\n"
        f"Şimdi sadece top metrelerini peş peşe yazın veya sesle okuyun:\n"
        f"Örn: `52.4, 48, 55.2, 60.1, 49.5`\n\n"
        f"• Hata olursa: `geri al` veya alttaki Geri Al tuşu\n"
        f"• Raf/Renk değişince: `raf B2` veya `renk 5322`\n"
        f"• Bitince: `sayım kapat`"
    )


def _sayim_partisi_kaydet(user_id, metreler, kullanici_adi="Telegram Sayım"):
    with _ISLEM_KILIDI:
        oturum = _AKTIF_SAYIM_OTURUMLARI.get(user_id)
    if not oturum:
        return "⚠️ Aktif sayım oturumu bulunamadı.", None

    gecerli = [round(float(m), 2) for m in metreler if float(m) > 0]
    if not gecerli:
        return "⚠️ Geçerli metre bulunamadı.", None

    parti_mt = round(sum(gecerli), 2)
    yedek_id = _yedek_al(
        user_id,
        f"Seri Sayım ({oturum['renk_no']}: +{len(gecerli)} Top / {parti_mt:,.2f} mt)",
        ["toplar"],
    )

    zaman = _tr_damga()
    tarih_kisa = _tr_simdi().strftime("%d.%m.%Y")
    yeni_satirlar = []
    baslangic_id = oturum["son_id"]
    cur_id = baslangic_id

    for mt_v in gecerli:
        cur_id += 1
        yeni_satirlar.append([
            cur_id,
            oturum["renk_no"],
            "Depo Sayım",
            "-",
            tr_sayi_yaz(mt_v),
            tr_sayi_yaz(0.0),
            oturum["durum"],
            "",
            kullanici_adi,
            zaman,
            metin_hucre_temizle(oturum["raf_no"]),
            f"[{tarih_kisa} Seri Sayım]",
        ])

    ws_toplar.append_rows(yeni_satirlar, value_input_option="USER_ENTERED")
    _cache_temizle("toplar")

    with _ISLEM_KILIDI:
        oturum["son_id"] = cur_id
        oturum["toplam_top"] += len(gecerli)
        oturum["toplam_mt"] = round(oturum["toplam_mt"] + parti_mt, 2)
        oturum["son_parti"] = {
            "baslangic_id": baslangic_id + 1,
            "bitis_id": cur_id,
            "adet": len(gecerli),
            "metre": parti_mt,
            "yedek_id": yedek_id,
        }
        ozet_top = oturum["toplam_top"]
        ozet_mt = oturum["toplam_mt"]

    metin = (
        f"✅ *+{len(gecerli)} Top ({parti_mt:,.2f} mt)* → `#{baslangic_id + 1}..#{cur_id}`\n"
        f"📦 `{oturum['renk_no']}` {oturum['kalite_ad']} {oturum['renk_adi']} | Raf: `{oturum['raf_no'] or '-'}`\n"
        f"📊 Oturum Toplamı: *{ozet_top} Top* • *{ozet_mt:,.2f} mt*"
    )
    return metin, _geri_al_butonu_ekle(yedek_id)


def _sayim_son_parti_geri_al(user_id):
    with _ISLEM_KILIDI:
        oturum = _AKTIF_SAYIM_OTURUMLARI.get(user_id)
        if not oturum or not oturum.get("son_parti"):
            return None
        parti = oturum["son_parti"]

    silinecek_idler = {str(i) for i in range(parti["baslangic_id"], parti["bitis_id"] + 1)}
    tum_satirlar = ws_toplar.get_all_values()
    if len(tum_satirlar) <= 1:
        return "⚠️ Tablo boş."

    baslik = tum_satirlar[0]
    kalan = [baslik] + [r for r in tum_satirlar[1:] if str(r[0]).strip() not in silinecek_idler]
    ws_toplar.clear()
    ws_toplar.update("A1", kalan, value_input_option="USER_ENTERED")
    _cache_temizle("toplar")

    with _ISLEM_KILIDI:
        oturum["son_id"] = parti["baslangic_id"] - 1
        oturum["toplam_top"] = max(0, oturum["toplam_top"] - parti["adet"])
        oturum["toplam_mt"] = round(max(0.0, oturum["toplam_mt"] - parti["metre"]), 2)
        if parti.get("yedek_id"):
            _GERI_AL_YEDEKLERI.pop(parti["yedek_id"], None)
        oturum["son_parti"] = None

    return f"↩️ *Geri Alındı:* Son *{parti['adet']} Top* ({parti['metre']:,.2f} mt) silindi."


def _excel_csv_toplu_sayim_hazirla(dosya_bytes, dosya_adi):
    try:
        if dosya_adi.lower().endswith(".csv"):
            df = pd.read_csv(io.BytesIO(dosya_bytes))
        else:
            df = pd.read_excel(io.BytesIO(dosya_bytes))
    except Exception as e:
        return None, None, f"❌ Dosya okunamadı: `{e}`"

    if df.empty:
        return None, None, "⚠️ Yüklenen dosya boş."

    kolon_map = {_metin_normalize_tr(c): c for c in df.columns}
    col_renk_no = next((kolon_map[k] for k in ("renk no", "renk kodu", "kod", "kartela", "renk_no") if k in kolon_map), None)
    col_kalite = next((kolon_map[k] for k in ("kalite", "kalite adi", "kalite ad", "kumas", "kalite_ad") if k in kolon_map), None)
    col_renk_ad = next((kolon_map[k] for k in ("renk", "renk adi", "renk ad", "renk_adi") if k in kolon_map), None)
    col_metre = next((kolon_map[k] for k in ("metre", "mt", "metraj", "uzunluk") if k in kolon_map), None)
    col_kg = next((kolon_map[k] for k in ("kg", "kilo", "agirlik") if k in kolon_map), None)
    col_raf = next((kolon_map[k] for k in ("raf", "raf no", "raf_no", "konum") if k in kolon_map), None)
    col_durum = next((kolon_map[k] for k in ("durum", "havuz", "kalite durumu") if k in kolon_map), None)

    if not col_metre:
        return None, None, "⚠️ Dosyada `metre` (veya `mt`) kolonu bulunamadı."
    if not col_renk_no and not col_kalite:
        return None, None, "⚠️ Dosyada en azından `renk_no` veya `kalite_ad` kolonu bulunmalıdır."

    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela", taze=True)
    mevcut_kodlar = set(df_krt["renk_no"].astype(str).str.strip().apply(_tr_buyuk).tolist()) if not df_krt.empty else set()

    yeni_kartelalar = []
    hazir_satirlar = []
    toplam_mt = 0.0
    hatali_satir = 0

    for _, row in df.iterrows():
        mt_v = sayi_temizle(row.get(col_metre, 0))
        if mt_v <= 0:
            continue

        r_no = _tr_buyuk(row.get(col_renk_no, "")) if col_renk_no else ""
        k_ad = _tr_buyuk(row.get(col_kalite, "")) if col_kalite else ""
        r_ad = _tr_buyuk(row.get(col_renk_ad, "")) if col_renk_ad else ""

        if r_no.endswith(".0"):
            r_no = r_no[:-2]

        if not r_no and (k_ad or r_ad):
            aday = _akilli_kartela_adaylari_bul(f"{k_ad} {r_ad}", df_krt, max_aday=1)
            if aday and aday[0][0] >= 0.70:
                r_no = _tr_buyuk(aday[0][1])

        if not r_no:
            hatali_satir += 1
            continue

        if r_no not in mevcut_kodlar:
            mevcut_kodlar.add(r_no)
            yeni_kartelalar.append([
                metin_hucre_temizle(r_no),
                metin_hucre_temizle(k_ad or "TANIMSIZ KALİTE"),
                metin_hucre_temizle(r_ad),
                "",
            ])

        kg_v = sayi_temizle(row.get(col_kg, 0)) if col_kg else 0.0
        raf_v = _tr_buyuk(row.get(col_raf, "")) if col_raf else ""
        durum_raw = str(row.get(col_durum, "Depoda")).strip() if col_durum else "Depoda"
        durum_v = "Hatalı" if durum_raw.lower().startswith("hat") else "Depoda"

        toplam_mt += mt_v
        hazir_satirlar.append({
            "renk_no": r_no,
            "metre": round(mt_v, 2),
            "kg": round(kg_v, 2),
            "durum": durum_v,
            "raf_no": raf_v,
        })

    if not hazir_satirlar:
        return None, None, "⚠️ Dosyada içe aktarılacak geçerli satır bulunamadı."

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "excel_toplu_sayim",
            "dosya_adi": dosya_adi,
            "yeni_kartelalar": yeni_kartelalar,
            "satirlar": hazir_satirlar,
            "toplam_mt": round(toplam_mt, 2),
        }

    ek_uyari = f"\n• *Atlanan (Kodsuz) Satır:* {hatali_satir}" if hatali_satir else ""
    ozet = (
        f"📥 *TOPLU SAYIM DOSYASI ONAYI*\n"
        f"• *Dosya:* `{dosya_adi}`\n"
        f"• *Eklenecek Top:* *{len(hazir_satirlar)} Top*\n"
        f"• *Toplam Metraj:* *{toplam_mt:,.2f} mt*\n"
        f"• *Yeni Açılacak Kartela:* *{len(yeni_kartelalar)} Adet*"
        f"{ek_uyari}\n\n"
        f"Onayladığınızda bu toplar depoya kaydedilecektir:"
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Onayla & Stoğa Aktar", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _manuel_stok_ekle_hazirla(renk_no, renk_veya_kalite, metreler, hedef_durum="Depoda", raf_no="", tedarikci="Depo Giriş", aciklama=""):
    gecerli_mt = [round(float(sayi_temizle(m)), 2) for m in (metreler or []) if sayi_temizle(m) > 0]
    if not gecerli_mt:
        return None, None, "⚠️ Stoğa eklenecek top metrelerini belirtin (Örn: `5321 siyah 45.2, 50, 48.5`)."

    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela", taze=True)
    hedef_r_no = _tr_buyuk(renk_no)
    k_ad, r_ad = "", ""

    if hedef_r_no and not df_krt.empty:
        esl = df_krt[df_krt["renk_no"].astype(str).str.strip().apply(_tr_buyuk) == hedef_r_no]
        if not esl.empty:
            k_ad = str(esl.iloc[0].get("kalite_ad", "")).strip()
            r_ad = str(esl.iloc[0].get("renk_adi", "")).strip()

    if not k_ad:
        adaylar = _akilli_kartela_adaylari_bul(renk_veya_kalite or hedef_r_no, df_krt, max_aday=4)
        if not adaylar:
            return None, None, f"⚠️ Kartelada '{renk_veya_kalite or hedef_r_no}' ile eşleşen kumaş bulunamadı."
        if len(adaylar) > 1 and adaylar[0][0] < 0.92:
            secim_id = uuid.uuid4().hex[:10]
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[secim_id] = {
                    "tip": "stok_ekle_renk_secim",
                    "metreler": gecerli_mt,
                    "hedef_durum": hedef_durum,
                    "raf_no": raf_no,
                    "tedarikci": tedarikci,
                    "aciklama": aciklama,
                }
            markup = types.InlineKeyboardMarkup()
            for _, r_no, ka, ra, _, _ in adaylar:
                lbl = f"{r_no} • {ka} {ra}".strip()[:48]
                markup.row(types.InlineKeyboardButton(lbl, callback_data=f"eklerenk_{secim_id}_{r_no}"))
            markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{secim_id}"))
            return secim_id, markup, f"*'{renk_veya_kalite or hedef_r_no}'* için hangi kartelaya top eklenecek?"
        _, hedef_r_no, k_ad, r_ad, _, _ = adaylar[0]

    durum_temiz = "Hatalı" if str(hedef_durum).strip().lower().startswith("hat") else "Depoda"
    toplam_mt = round(sum(gecerli_mt), 2)
    islem_id = uuid.uuid4().hex[:10]

    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "manuel_stok_ekle",
            "renk_no": hedef_r_no,
            "kalite_ad": k_ad,
            "renk_adi": r_ad,
            "metreler": gecerli_mt,
            "durum": durum_temiz,
            "raf_no": _tr_buyuk(raf_no),
            "tedarikci": tedarikci or "Depo Giriş",
            "aciklama": aciklama,
        }

    metre_detay = ", ".join(f"{m:.2f}m" for m in gecerli_mt)
    ozet = (
        f"➕ *STOĞA YENİ TOP EKLEME ONAYI*\n"
        f"• *Kartela:* `{hedef_r_no}` — *{k_ad} {r_ad}*\n"
        f"• *Havuz / Raf:* {durum_temiz} / `{_tr_buyuk(raf_no) or '-'}`\n"
        f"• *Eklenecek:* *{len(gecerli_mt)} Top* • *{toplam_mt:,.2f} mt*\n"
        f"• *Metreler:* `{metre_detay}`"
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Onayla & Stoğa Ekle", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _tum_musteri_kayitlarini_getir(taze=False):
    df_mus = _ws_to_df_bot(ws_musteriler, MUSTERI_KOLONLARI, cache_key="musteriler", taze=taze)
    if df_mus.empty:
        return []

    aday_kolonlar = [
        c for c in df_mus.columns
        if _metin_normalize_tr(c) in ("firma adi", "firma", "musteri adi", "musteri", "unvan", "cari adi")
    ]
    ad_kolonu = aday_kolonlar[0] if aday_kolonlar else df_mus.columns[0]

    mail_kolonlar = [
        c for c in df_mus.columns
        if _metin_normalize_tr(c) in ("eposta", "e posta", "mail", "email")
    ]
    mail_kolonu = mail_kolonlar[0] if mail_kolonlar else None

    tel_kolonlar = [
        c for c in df_mus.columns
        if _metin_normalize_tr(c) in ("telefon", "tel", "gsm", "cep")
    ]
    tel_kolonu = tel_kolonlar[0] if tel_kolonlar else None

    sonuc = []
    gorulen = set()
    for _, r in df_mus.iterrows():
        ad = str(r.get(ad_kolonu, "")).strip()
        if not ad or _metin_normalize_tr(ad) in ("firma adi", "musteri adi", "firma"):
            continue
        key = _metin_normalize_tr(ad)
        if key in gorulen:
            continue
        gorulen.add(key)
        eposta = str(r.get(mail_kolonu, "")).strip() if mail_kolonu else ""
        tel = str(r.get(tel_kolonu, "")).strip() if tel_kolonu else ""
        sonuc.append((ad, eposta, tel))
    return sonuc


def _gercek_musteri_listesi_getir(arama=""):
    musteriler = _tum_musteri_kayitlarini_getir()
    if not musteriler:
        return "Sistemde kayıtlı müşteri/cari bulunmuyor."

    q = _metin_normalize_tr(arama)
    filtreli = musteriler
    if q and q not in ("tumu", "hepsi", "musteri", "musteriler", "cari", "cariler", "liste"):
        filtreli = [m for m in musteriler if q in _metin_normalize_tr(m[0])]

    if not filtreli:
        return f"'{arama}' ile eşleşen müşteri bulunamadı. (Toplam kayıtlı cari: *{len(musteriler)}*)"

    baslik = (
        f"🏢 *KAYITLI MÜŞTERİ / CARİ LİSTESİ*\n"
        f"Toplam Kayıtlı Cari: *{len(musteriler)} Firma*"
        + (f" (Filtrelenen: *{len(filtreli)}*)" if len(filtreli) != len(musteriler) else "")
        + "\n────────────────────\n"
    )
    satirlar = []
    for idx, (ad, mail, tel) in enumerate(filtreli, start=1):
        detay = []
        if tel:
            detay.append(tel)
        if mail:
            detay.append(mail)
        ek = f" _({', '.join(detay)})_" if detay else ""
        satirlar.append(f"{idx}. *{ad}*{ek}")

    return baslik + "\n".join(satirlar)


def _hazir_stok_gorseli_uret(kalite_filtre="", haric_filtre=""):
    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar")
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")

    if df_toplar.empty:
        return None, "Depoda kayıtlı top bulunmuyor."

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return None, "Depoda hazır stok bulunmuyor."

    dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
    dep["metre_num"] = dep["metre"].apply(sayi_temizle)
    dep["kg_num"] = dep["kg"].apply(sayi_temizle)

    if not df_krt.empty:
        df_krt["renk_no"] = df_krt["renk_no"].astype(str).str.strip()
        dep = dep.merge(df_krt[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    else:
        dep["kalite_ad"] = ""
        dep["renk_adi"] = ""

    dep["kalite_ad"] = dep["kalite_ad"].fillna("Diğer Kumaşlar").astype(str).str.strip()
    dep["renk_adi"] = dep["renk_adi"].fillna("").astype(str).str.strip()

    q = _metin_normalize_tr(kalite_filtre)
    if q and q not in ("tumu", "hepsi", "hazir", "stok", "gorsel", "gorseli", "sistemdeki"):
        for k in [w for w in q.split() if w]:
            if dep.empty:
                break
            m1 = dep["kalite_ad"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
            m2 = dep["renk_no"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
            m3 = dep["renk_adi"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
            dep = dep[m1 | m2 | m3]

    hq = _metin_normalize_tr(haric_filtre)
    if hq and not dep.empty:
        haric_parcalar = [p.strip() for p in re.split(r"[,;/]+", hq) if p.strip()]
        for parca in haric_parcalar:
            kelimeler = [w for w in parca.split() if w]
            if not kelimeler:
                continue
            eslesme = pd.Series(True, index=dep.index)
            for k in kelimeler:
                m1 = dep["kalite_ad"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
                m2 = dep["renk_no"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
                m3 = dep["renk_adi"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
                eslesme &= (m1 | m2 | m3)
            dep = dep[~eslesme]

    if dep.empty:
        return None, "Belirtilen filtrelere uygun hazır stok bulunamadı."

    hazir_stok_ozet = (
        dep.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False)
        .agg(Top=("id", "count"), Metre=("metre_num", "sum"), Kg=("kg_num", "sum"))
        .sort_values(["kalite_ad", "Metre"], ascending=[True, False])
        .reset_index(drop=True)
    )

    png_bytes = stok_katalog_gorseli_olustur(hazir_stok_ozet)
    toplam_top = int(hazir_stok_ozet["Top"].sum())
    toplam_mt = float(hazir_stok_ozet["Metre"].sum())

    notlar = []
    if q and q not in ("tumu", "hepsi", "hazir", "stok", "gorsel", "gorseli", "sistemdeki"):
        notlar.append(f"Filtre: {kalite_filtre}")
    if hq:
        notlar.append(f"Hariç: {haric_filtre}")
    ek_bilgi = f" [{', '.join(notlar)}]" if notlar else ""

    return png_bytes, f"🖼️ *Hazır Stok Görseli*{ek_bilgi} ({toplam_top} Top • {toplam_mt:,.2f} mt)"


def _akilli_kartela_adaylari_bul(sorgu_metni, df_kartela, df_depoda=None, max_aday=5):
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
    stop_words = {
        "ne", "kadar", "var", "kac", "top", "metre", "mt", "stok", "durumu",
        "gonder", "ayir", "sevk", "et", "olacak", "kumas", "renk", "elimizde",
        "depoda", "kaldi", "teker", "liste", "listesi", "listesini", "toplarin",
        "gormek", "istiyorum", "bugun", "dun", "gelen", "gelenler", "hepsi", "tumu",
        "ekle", "ekleyelim", "giris", "yap", "alalim", "depoya"
    }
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

        if skor >= 0.52:
            t_adet, t_mt = stok_map.get(r_no, (0, 0.0))
            adaylar.append((round(skor, 3), r_no, k_ad, r_ad, t_adet, t_mt))

    adaylar.sort(key=lambda x: (x[0], x[4] > 0, x[5]), reverse=True)
    return adaylar[:max_aday]


def _akilli_musteri_adaylari_bul(firma_sorgu, max_aday=4):
    musteriler = _tum_musteri_kayitlarini_getir()
    if not firma_sorgu or not musteriler:
        return []

    qf = _metin_normalize_tr(firma_sorgu)
    q_kelimeler = [w for w in qf.split() if len(w) >= 2]
    adaylar = []

    for f_ad, f_mail, _ in musteriler:
        fn = _metin_normalize_tr(f_ad)
        f_kelimeler = [w for w in fn.split() if len(w) >= 2]

        if qf == fn:
            skor = 1.0
        elif fn in qf or qf in fn:
            skor = 0.96
        else:
            ortak = sum(1 for fw in f_kelimeler if any(fw in qw or qw in fw for qw in q_kelimeler))
            kelime_orani = (ortak / len(f_kelimeler)) if f_kelimeler else 0.0
            benzerlik = difflib.SequenceMatcher(None, qf, fn).ratio()
            skor = max(kelime_orani * 0.92, benzerlik)

        if skor >= 0.45:
            adaylar.append((round(skor, 3), f_ad, f_mail))

    adaylar.sort(key=lambda x: x[0], reverse=True)
    return adaylar[:max_aday]


def _tam_sistem_baglami():
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_toplar = ex.submit(_ws_to_df_bot, ws_toplar, TOPLAR_KOLONLARI, "toplar")
        f_krt = ex.submit(_ws_to_df_bot, ws_kartela, KARTELA_KOLONLARI, "kartela")
        f_svk = ex.submit(_ws_to_df_bot, ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat")
        f_mus = ex.submit(_tum_musteri_kayitlarini_getir)
        f_not = ex.submit(_kalici_hafiza_notlarini_getir)

        df_toplar = f_toplar.result()
        df_krt = f_krt.result()
        df_svk = f_svk.result()
        musteri_kayitlari = f_mus.result()
        kalici_notlar = f_not.result()

    krt_map = {}
    kartela_listesi = []
    if not df_krt.empty:
        for _, r in df_krt.iterrows():
            r_no = str(r.get("renk_no", "")).strip()
            k_ad = str(r.get("kalite_ad", "")).strip()
            r_ad = str(r.get("renk_adi", "")).strip()
            if r_no:
                krt_map[r_no] = (k_ad, r_ad)
                kartela_listesi.append(f"{r_no}:{k_ad} {r_ad}".strip())

    depoda_satirlar = []
    hatali_satirlar = []
    ozet_satirlar = []

    if not df_toplar.empty:
        df_toplar["id_num"] = pd.to_numeric(df_toplar["id"], errors="coerce").fillna(0).astype(int)
        df_toplar = df_toplar.sort_values("id_num", ascending=False)

        dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
        if not dep.empty:
            dep["renk_no_s"] = dep["renk_no"].astype(str).str.strip()
            dep["mt_num"] = dep["metre"].apply(sayi_temizle)
            for r_no, grp in dep.groupby("renk_no_s"):
                k_ad, r_ad = krt_map.get(r_no, ("Tanımsız", ""))
                ozet_satirlar.append(
                    f"Kod:{r_no}|{k_ad} {r_ad}->{len(grp)} Top({float(grp['mt_num'].sum()):.1f}m)"
                )

            for _, r in dep.head(50).iterrows():
                r_no = str(r.get("renk_no", "")).strip()
                k_ad, r_ad = krt_map.get(r_no, ("Tanımsız", ""))
                mt_v = sayi_temizle(r.get("metre", 0))
                raf = str(r.get("raf_no", "")).strip()
                tarih_giris = str(r.get("ekleme_tarihi", "")).strip().split(" ")[0]
                depoda_satirlar.append(
                    f"ID:{int(r['id_num'])}|{k_ad} {r_no} {r_ad}|{mt_v:.1f}m|Raf:{raf or '-'}|Grs:{tarih_giris or '-'}"
                )

        hat = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Hatalı"].copy()
        for _, r in hat.head(30).iterrows():
            r_no = str(r.get("renk_no", "")).strip()
            k_ad, r_ad = krt_map.get(r_no, ("Tanımsız", ""))
            mt_v = sayi_temizle(r.get("metre", 0))
            not_s = str(r.get("konum_notu", "")).strip()
            hatali_satirlar.append(f"ID:{int(r['id_num'])}|{k_ad} {r_no} {r_ad}|{mt_v:.1f}m|{not_s}")

    svk_satirlar = []
    if not df_svk.empty:
        firma_kol = _svk_firma_kolonu_bul(df_svk)
        for _, r in df_svk.tail(25).iloc[::-1].iterrows():
            r_no = str(r.get("renk_no", "")).strip()
            k_ad, r_ad = krt_map.get(r_no, ("", ""))
            kumas_bilgi = f"{k_ad} {r_ad}".strip() or r_no
            musteri_val = str(r.get(firma_kol, "")).strip()
            svk_satirlar.append(
                f"Fis:{r.get('fis_no','')}|Tar:{r.get('tarih','')}|Mus:{musteri_val}|Kumas:{kumas_bilgi}({r_no})|Top:{r.get('top_id','')}|{r.get('metre','')}m"
            )

    musteriler = [m[0] for m in musteri_kayitlari]
    simdi_tr = _tr_simdi()
    return {
        "bugun": simdi_tr.strftime("%d.%m.%Y"),
        "saat": simdi_tr.strftime("%H:%M"),
        "ozet": "\n".join(ozet_satirlar) or "Depo boş",
        "depoda_detay": "\n".join(depoda_satirlar) or "Depoda top yok",
        "hatali_detay": "\n".join(hatali_satirlar) or "Hatalı top yok",
        "son_sevkiyatlar": "\n".join(svk_satirlar) or "Sevkiyat kaydı yok",
        "kartela": ", ".join(kartela_listesi) or "Kartela boş",
        "musteri_sayisi": len(musteri_kayitlari),
        "musteriler": ", ".join(musteriler) or "Müşteri yok",
        "kalici_hafiza": "\n".join(kalici_notlar) or "Henüz özel not yok",
    }


def _deepseek_json_cagir(deepseek_key, sistem_prompt, kullanici_mesaji):
    url = "https://api.deepseek.com/chat/completions"
    payload = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": sistem_prompt},
            {"role": "user", "content": kullanici_mesaji},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {deepseek_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    ham_cevap = body["choices"][0]["message"]["content"].strip()
    if "```" in ham_cevap:
        ham_cevap = re.sub(r"^```[a-zA-Z]*\n?", "", ham_cevap)
        ham_cevap = re.sub(r"\n?```$", "", ham_cevap).strip()
    return json.loads(ham_cevap)


def _gemini_json_cagir(gemini_key, prompt, ses_bytes=None, mime_tipi="audio/ogg", metin_komut=None):
    client = genai.Client(api_key=gemini_key)
    aday_modeller = ["gemini-2.5-flash", "gemini-2.5-pro"]
    try:
        aktif_modeller = [
            m.name.replace("models/", "")
            for m in client.models.list()
            if "generateContent" in (getattr(m, "supported_actions", None) or [])
            and ("flash" in m.name.lower() or "pro" in m.name.lower())
        ]
        for am in aktif_modeller:
            if am not in aday_modeller:
                aday_modeller.append(am)
    except Exception:
        pass

    son_hata = None
    for model_adi in aday_modeller:
        try:
            if ses_bytes is not None:
                icerik = [prompt, gtypes.Part.from_bytes(data=ses_bytes, mime_type=mime_tipi)]
            else:
                icerik = [prompt, f"Patronun mesajı: {metin_komut}"]

            resp = client.models.generate_content(
                model=model_adi,
                contents=icerik,
                config=gtypes.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            ham_cevap = (resp.text or "").strip()
            if not ham_cevap:
                continue
            if "```" in ham_cevap:
                ham_cevap = re.sub(r"^```[a-zA-Z]*\n?", "", ham_cevap)
                ham_cevap = re.sub(r"\n?```$", "", ham_cevap).strip()
            return json.loads(ham_cevap)
        except Exception as e:
            son_hata = e
            continue
    raise RuntimeError(f"Gemini yanıt vermedi: {son_hata}")


def _dogaclama_komut_coz(user_id, ses_bytes=None, mime_tipi="audio/ogg", metin_komut=None):
    deepseek_key = _secrets_den_deger_bul(["DEEPSEEK_API_KEY", "deepseek_api_key"])
    gemini_key = _secrets_den_deger_bul(["GEMINI_API_KEY", "GOOGLE_API_KEY", "gemini_api_key"])

    if not deepseek_key and not gemini_key:
        return None, "⚠️ Secrets kasasında `DEEPSEEK_API_KEY` veya `GEMINI_API_KEY` bulunamadı."

    baglam = _tam_sistem_baglami()

    with _ISLEM_KILIDI:
        onceki_sohbet = _SOHBET_GECMISI.get(user_id, [])[-6:]
    gecmis_metni = "\n".join(onceki_sohbet) if onceki_sohbet else "Yok"

    prompt = (
        "Sen Haccar Tekstil'in kıdemli depo müdürü, sevkiyat sorumlusu ve akıllı ERP operasyon asistanısın.\n"
        f"BUGÜNÜN TARİHİ (TÜRKİYE SAATİ): {baglam['bugun']} (Saat: {baglam['saat']})\n\n"
        "SENİN DÜŞÜNME BİÇİMİN VE İŞLETME JARGONU:\n"
        "1. Patron (Emir Bey) seninle yazılım komutu gibi değil, sahadaki depo şefiyle konuşur gibi doğal, kısa ve eksiltili cümlelerle konuşur. Satır aralarını ve gerçek niyeti tıpkı tecrübeli bir insan gibi çıkar.\n"
        "2. SOHBET SÜREKLİLİĞİ: Eğer kullanıcı yarım veya zamirli bir takip cümlesi kurarsa ('peki bu ay?', 'iadeleri de düş', 'bunu PDF gönder', 'kimlere sevk etmişiz bu renkten', '2 top daha ekle', 'onu hatalıya ayır'), MUTLAKA '7. SON SOHBET GEÇMİŞİ' içindeki bir önceki konuyu, firmayı, fiş numarasını veya kumaşı/renk kodunu devralarak niyeti tamamla.\n"
        "3. DEPO SAYIM VE TOP EKLEME KOMUTLARI:\n"
        "   - Kullanıcı seri sayım modu başlatmak isterse ('sayım aç 5321 süper tafta siyah raf A1', '5321 sayımına başla'), aksiyon='sayim_baslat' seç.\n"
        "   - Kullanıcı doğrudan top metreleri vererek stoğa top eklemek isterse ('5321 siyaha 48.5, 52, 49.2 ekle', 'depoya 3 top 50 metre süper tafta siyah giriş yap'), aksiyon='stok_ekle' seç ve metreleri 'yeni_metreler' dizisine yaz.\n"
        "   - Kullanıcı son yaptığı yanlış işlemi geri almak isterse ('son işlemi geri al', 'yanlış oldu geri al', 'iptal et yaptığımı'), aksiyon='son_islemi_geri_al' seç.\n"
        "4. TEKSTİL & DOKUMA SEKTÖRÜ SÖZLÜĞÜ:\n"
        "   - Kaliteler: Süper tafta, memory tafta, vera organze, turlu krep, aerobin crinkle saten, abraham saten, ipek şantuk vb.\n"
        "   - 'Top / Rulo': Tekstil rulosu (her birinin benzersiz ID numarası ve metresi vardır).\n"
        "   - 'Çeki / Çeki listesi / İrsaliye / Fiş': Sevkiyat belgesi ve PDF'i.\n"
        "   - 'Defolu / İkinci kalite / Hatalı / Lekeli / Patlak': Hatalı havuzu.\n"
        "   - 'Kesim / Parsiyel / Parça': Bir toptan belli bir metre kesilip satılması veya numune/fire düşülmesi.\n"
        "   - 'Mahsup / Cari / Mutabakat / Ne aldılar / Ne gönderdik / Kimlere sevk etmişiz': Müşteri sevkiyat ve iade hesap özeti.\n"
        "5. ÖĞRENME & HAFIZA: Kullanıcı bir kural, kısaltma, tercih veya hatırlatma söylerse ('bundan sonra ...', 'unutma ...', '... deyince ... anla', 'not al ...'), aksiyon='hafiza_ogren' seç ve kuralı netleştirip 'kural_notu' alanına yaz.\n"
        "6. GERÇEKLİK KURALI: Veri tabanındaki listelerde olmayan Top ID, fiş no, müşteri veya metre rakamı ASLA UYDURMA.\n"
        "7. Her zaman TEK BİR JSON NESNESİ ({...}) döndür.\n\n"
        f"0. ÖĞRENİLMİŞ İŞLETME HAFIZASI & PATRON KURALLARI:\n{baglam['kalici_hafiza']}\n\n"
        f"1. DEPO STOK ÖZETİ:\n{baglam['ozet']}\n\n"
        f"2. DEPODAKİ SON TOPLAR:\n{baglam['depoda_detay']}\n\n"
        f"3. HATALI HAVUZUNDAKİ TOPLAR:\n{baglam['hatali_detay']}\n\n"
        f"4. SON SEVKİYATLAR:\n{baglam['son_sevkiyatlar']}\n\n"
        f"5. KAYITLI KARTELA RENKLERİ:\n{baglam['kartela']}\n\n"
        f"6. KAYITLI MÜŞTERİ CARİLERİ (TOPLAM {baglam['musteri_sayisi']} FİRMA):\n{baglam['musteriler']}\n\n"
        f"7. SON SOHBET GEÇMİŞİ:\n{gecmis_metni}\n\n"
        "YALNIZCA aşağıdaki JSON nesnesini döndür:\n"
        "{\n"
        '  "transkript": "kullanıcının söylediklerinin veya yazdıklarının Türkçe metni",\n'
        '  "aksiyon": "yanit_ver" | "son_islemi_geri_al" | "stok_ekle" | "sayim_baslat" | "hafiza_ogren" | "hazir_stok_gorseli" | "top_listesi" | "musteri_listesi" | "musteri_mutabakat" | "sevkiyat_hazirla" | "hatali_satis" | "iade_stok_ekle" | "numune_dus" | "hatali_ayir" | "saglam_al" | "raf_guncelle" | "fis_pdf_gonder" | "musteri_ekle" | "kartela_ekle" | "sevkiyat_iptal",\n'
        '  "yanit_metni": "aksiyon yanit_ver ise insani, doğal, net ve yalnızca gerçek verilere dayalı Türkçe cevap",\n'
        '  "kural_notu": "aksiyon hafiza_ogren ise kalıcı kaydedilecek kural/jargon özeti",\n'
        '  "kategori": "aksiyon hafiza_ogren ise kategori",\n'
        '  "arama_filtre": "dahil edilecek kalite/renk/firma filtresi",\n'
        '  "haric_filtre": "hariç tutulacak kalite veya renk",\n'
        '  "donem_ay": "musteri_mutabakat için MM.YYYY formatında ay-yıl veya \'tumu\'",\n'
        '  "firma": "firma adı (tüm müşteriler soruluyorsa boş bırak)",\n'
        '  "telefon": "",\n'
        '  "eposta": "",\n'
        '  "adres": "",\n'
        '  "renk_no": "",\n'
        '  "kalite_ad": "",\n'
        '  "renk_adi": "",\n'
        '  "renk_veya_kalite": "",\n'
        '  "top_idleri": [],\n'
        '  "satilacak_metre": 0.0,\n'
        '  "yeni_metreler": [],\n'
        '  "hedef_durum": "Depoda" | "Hatalı",\n'
        '  "adet": 0,\n'
        '  "ambar": "",\n'
        '  "dusulecek_metre": 0.0,\n'
        '  "raf_no": "",\n'
        '  "aciklama": "",\n'
        '  "fis_no": ""\n'
        "}\n\n"
        "AKSİYON YÖNLENDİRME İPUÇLARI:\n"
        "- Son yapılan işlemi geri alma ('geri al', 'son işlemi geri al', 'yanlış oldu geri al') -> 'son_islemi_geri_al'.\n"
        "- Doğrudan top metreleriyle stoğa top ekleme -> 'stok_ekle'.\n"
        "- Seri sayım başlatma ('sayım aç', 'sayıma başla') -> 'sayim_baslat'.\n"
        "- Müşteriye giden kumaşlar, 'kimlere sevk etmişiz', sevkiyat/iade raporu, cari mutabakat -> 'musteri_mutabakat' (dönem belirtilmediyse 'donem_ay'='tumu', kumaş/renk varsa 'arama_filtre' veya 'renk_no' içine yaz; müşteri belirtilmediyse 'firma' boş kalsın).\n"
        "- Görsel/katalog/WhatsApp'a atmalık stok resmi -> 'hazir_stok_gorseli'.\n"
        "- Top bazlı döküm -> 'top_listesi'.\n"
        "- Özet stok, analiz, karşılaştırma veya netleştirme -> 'yanit_ver'.\n"
        "- Hatalı havuzdan satış veya parça kesim -> 'hatali_satis'.\n"
        "- Depodan müşteriye sevkiyat -> 'sevkiyat_hazirla'.\n"
        "- Müşteriden dönen iade -> 'iade_stok_ekle'.\n"
        "- Numune/fire düşümü -> 'numune_dus', hatalıya ayırma -> 'hatali_ayir', sağlama alma -> 'saglam_al', raf güncelleme -> 'raf_guncelle', çeki listesi/fiş PDF -> 'fis_pdf_gonder', cari açma -> 'musteri_ekle', kartela açma -> 'kartela_ekle', fiş iptali -> 'sevkiyat_iptal'."
    )

    parsed = None
    son_hata = None
    kullanilan_motor = ""

    if ses_bytes is not None:
        if not gemini_key:
            return None, "⚠️ Ses kaydı çözmek için Secrets kasasında `GEMINI_API_KEY` gereklidir."
        try:
            parsed = _gemini_json_cagir(gemini_key, prompt, ses_bytes=ses_bytes, mime_tipi=mime_tipi)
            kullanilan_motor = "Gemini"
        except Exception as e:
            son_hata = e
    else:
        if deepseek_key:
            try:
                parsed = _deepseek_json_cagir(deepseek_key, prompt, f"Patronun mesajı: {metin_komut}")
                kullanilan_motor = "DeepSeek"
            except Exception as e:
                son_hata = e
        if parsed is None and gemini_key:
            try:
                parsed = _gemini_json_cagir(gemini_key, prompt, metin_komut=metin_komut)
                kullanilan_motor = "Gemini"
            except Exception as e:
                son_hata = e

    if parsed is None:
        raise RuntimeError(f"Yapay zeka yanıt vermedi: {son_hata}")

    if isinstance(parsed, list):
        parsed = parsed[0] if (parsed and isinstance(parsed[0], dict)) else {}
    if not isinstance(parsed, dict):
        parsed = {"aksiyon": "yanit_ver", "yanit_metni": str(parsed)}

    parsed["_motor"] = kullanilan_motor
    _sohbet_gecmisi_ekle(user_id, "Emir", parsed.get("transkript") or metin_komut or "")
    return parsed, None


def _musteri_mutabakat_raporu_getir(firma_sorgu="", donem_ay="", kumas_filtre=""):
    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat")
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")

    if df_svk.empty:
        return "Sistemde sevkiyat veya iade hareketi bulunmuyor."

    firma_kol = _svk_firma_kolonu_bul(df_svk)
    df_svk["mt_num"] = df_svk["metre"].apply(sayi_temizle)
    df_svk["kg_num"] = df_svk["kg"].apply(sayi_temizle)
    df_svk["fis_upper"] = df_svk["fis_no"].astype(str).str.strip().str.upper()
    df_svk["firma_temiz"] = df_svk[firma_kol].astype(str).str.strip()
    df_svk["tarih_temiz"] = df_svk["tarih"].astype(str).str.strip()
    df_svk["renk_no_str"] = df_svk["renk_no"].astype(str).str.strip()

    krt_map = {}
    if not df_krt.empty:
        for _, r in df_krt.iterrows():
            krt_map[str(r["renk_no"]).strip()] = f"{r.get('kalite_ad', '')} {r.get('renk_adi', '')}".strip()

    df_svk["kumas_tam"] = df_svk["renk_no_str"].map(krt_map).fillna(df_svk["renk_no_str"])

    donem_q = str(donem_ay or "").strip().lower()
    if not donem_q:
        donem_q = "tumu"

    if donem_q not in ("tumu", "hepsi", "all"):
        df_svk = df_svk[df_svk["tarih_temiz"].str.endswith(donem_q)].copy()
        donem_etiket = donem_q
    else:
        donem_etiket = "Tüm Zamanlar"

    if df_svk.empty:
        return f"📅 *{donem_etiket}* dönemi için kayıtlı sevkiyat veya iade hareketi bulunamadı."

    gercek_firma = ""
    if firma_sorgu and _metin_normalize_tr(firma_sorgu) not in ("tumu", "hepsi", "musteriler", "firmalar", "kimlere"):
        adaylar = _akilli_musteri_adaylari_bul(firma_sorgu, max_aday=1)
        if adaylar and adaylar[0][0] >= 0.55:
            gercek_firma = adaylar[0][1]
            df_svk = df_svk[df_svk["firma_temiz"].apply(_metin_normalize_tr) == _metin_normalize_tr(gercek_firma)].copy()
        else:
            qf = _metin_normalize_tr(firma_sorgu)
            df_svk = df_svk[df_svk["firma_temiz"].apply(lambda x: qf in _metin_normalize_tr(x))].copy()
            gercek_firma = firma_sorgu

    if df_svk.empty:
        return f"📅 *{donem_etiket}* döneminde *{gercek_firma or firma_sorgu}* için hareket bulunamadı."

    kq = _metin_normalize_tr(kumas_filtre)
    filtre_notu = ""
    if kq and kq not in ("tumu", "hepsi", "kumas", "stok", "liste"):
        for w in [x for x in kq.split() if x]:
            m1 = df_svk["kumas_tam"].apply(lambda x: w in _metin_normalize_tr(x)).astype(bool)
            m2 = df_svk["renk_no_str"].apply(lambda x: w in _metin_normalize_tr(x)).astype(bool)
            df_svk = df_svk[m1 | m2].copy()
        filtre_notu = f"\n• *Kumaş Filtresi:* {kumas_filtre}"

    if df_svk.empty:
        hedef_etiket = f"*{gercek_firma}* için " if gercek_firma else ""
        return f"📅 *{donem_etiket}* döneminde {hedef_etiket}'{kumas_filtre}' sevkiyatı bulunamadı."

    df_svk["iade_mi"] = df_svk["fis_upper"].str.startswith("IADE") | (df_svk["mt_num"] < 0)

    if gercek_firma:
        sevk_df = df_svk[~df_svk["iade_mi"]]
        iade_df = df_svk[df_svk["iade_mi"]]

        sevk_top = len(sevk_df)
        sevk_mt = float(sevk_df["mt_num"].sum())
        iade_top = len(iade_df)
        iade_mt = abs(float(iade_df["mt_num"].sum()))
        net_top = sevk_top - iade_top
        net_mt = sevk_mt - iade_mt

        baslik = (
            f"📊 *MÜŞTERİ SEVKİYAT & İADE MUTABAKATI*\n"
            f"• *Müşteri:* {gercek_firma}\n"
            f"• *Dönem:* {donem_etiket}{filtre_notu}\n"
            f"────────────────────\n"
            f"📤 *Sevk Edilen:* *{sevk_top} Top* • *{sevk_mt:,.2f} mt*\n"
            f"↩️ *İade Alınan:* *{iade_top} Top* • *{iade_mt:,.2f} mt*\n"
            f"⚖️ *Net Kalan Satış:* *{net_top} Top* • *{net_mt:,.2f} mt*\n"
            f"────────────────────\n"
            f"*Fiş & Top Hareketleri:*\n"
        )

        fis_ozet = []
        for (f_no, f_tar, iade_flag, r_no), grp in df_svk.groupby(["fis_no", "tarih_temiz", "iade_mi", "renk_no_str"], sort=False):
            k_bilgi = krt_map.get(r_no, r_no)
            mt_sum = abs(float(grp["mt_num"].sum()))
            ikon = "↩️ İADE" if iade_flag else "📤 SEVK"
            fis_ozet.append(f"• `{f_tar}` | *{ikon}* (`{f_no}`) — *{k_bilgi}* (`{r_no}`): *{len(grp)} Top* ({mt_sum:,.2f} mt)")

        return baslik + "\n".join(fis_ozet[:40])

    satirlar = []
    genel_sevk_mt = 0.0
    genel_iade_mt = 0.0

    for f_ad, grp in df_svk.groupby("firma_temiz"):
        s_df = grp[~grp["iade_mi"]]
        i_df = grp[grp["iade_mi"]]
        s_mt = float(s_df["mt_num"].sum())
        i_mt = abs(float(i_df["mt_num"].sum()))
        n_mt = s_mt - i_mt
        genel_sevk_mt += s_mt
        genel_iade_mt += i_mt
        son_tar = str(grp["tarih_temiz"].iloc[-1]) if not grp.empty else "-"
        satirlar.append(
            f"🏢 *{f_ad}* _(Son: {son_tar})_\n"
            f"   Sevk: *{len(s_df)} Top* ({s_mt:,.2f} mt) | İade: *{len(i_df)} Top* ({i_mt:,.2f} mt) | Net: *{n_mt:,.2f} mt*"
        )

    baslik = (
        f"📊 *MÜŞTERİ SEVKİYAT DAĞILIMI ({donem_etiket})*{filtre_notu}\n"
        f"• *Toplam Sevk:* *{genel_sevk_mt:,.2f} mt*\n"
        f"• *Toplam İade:* *{genel_iade_mt:,.2f} mt*\n"
        f"• *Net Satış:* *{(genel_sevk_mt - genel_iade_mt):,.2f} mt*\n"
        f"────────────────────\n"
    )
    return baslik + "\n".join(satirlar)


def _hatali_satis_hazirla(firma_aranan, top_idleri, satilacak_mt=0.0, ambar_adi="", zorunlu_firma_adi=None):
    hedef_idler = [int(x) for x in (top_idleri or []) if str(x).strip().isdigit()]
    if not hedef_idler:
        return None, None, "⚠️ Hatalı havuzundan satılacak Top ID numarasını belirtin."
    if not firma_aranan and not zorunlu_firma_adi:
        return None, None, "⚠️ Satış yapılacak müşteri/firma adını belirtin."

    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat", taze=True)

    if df_toplar.empty:
        return None, None, "Veritabanında top kaydı bulunamadı."

    df_toplar["id_num"] = pd.to_numeric(df_toplar["id"], errors="coerce").fillna(0).astype(int)
    df_toplar["renk_no"] = df_toplar["renk_no"].astype(str).str.strip()
    df_toplar["metre_num"] = df_toplar["metre"].apply(sayi_temizle)
    df_toplar["kg_num"] = df_toplar["kg"].apply(sayi_temizle)

    if not df_krt.empty:
        df_krt["renk_no"] = df_krt["renk_no"].astype(str).str.strip()
        df_toplar = df_toplar.merge(df_krt[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    else:
        df_toplar["kalite_ad"] = ""
        df_toplar["renk_adi"] = ""

    df_toplar["kalite_ad"] = df_toplar["kalite_ad"].fillna("Tanımsız Kalite").astype(str).str.strip()
    df_toplar["renk_adi"] = df_toplar["renk_adi"].fillna("").astype(str).str.strip()

    secilen = df_toplar[
        (df_toplar["id_num"].isin(hedef_idler))
        & (df_toplar["durum"].astype(str).str.strip().isin(["Hatalı", "Depoda"]))
    ].copy()

    if secilen.empty:
        return None, None, f"Belirtilen Top ID ({hedef_idler}) Hatalı veya Depoda havuzunda bulunamadı."

    if satilacak_mt > 0 and len(secilen) > 1:
        return None, None, "⚠️ Parça metraj kesimli satış işlemini tek seferde bir top için belirtin."

    if zorunlu_firma_adi:
        gercek_firma = zorunlu_firma_adi
        tum_m = _tum_musteri_kayitlarini_getir()
        musteri_eposta = next((m[1] for m in tum_m if m[0] == zorunlu_firma_adi), "")
    else:
        musteri_adaylari = _akilli_musteri_adaylari_bul(firma_aranan, max_aday=4)
        if musteri_adaylari and musteri_adaylari[0][0] >= 0.85:
            gercek_firma = musteri_adaylari[0][1]
            musteri_eposta = musteri_adaylari[0][2]
        elif musteri_adaylari:
            secim_id = uuid.uuid4().hex[:10]
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[secim_id] = {
                    "tip": "hatali_satis_musteri_secim",
                    "top_idleri": hedef_idler,
                    "satilacak_metre": satilacak_mt,
                    "ambar": ambar_adi,
                    "adaylar": [m[1] for m in musteri_adaylari],
                }
            markup = types.InlineKeyboardMarkup()
            for idx, (_, m_ad, _) in enumerate(musteri_adaylari):
                markup.row(types.InlineKeyboardButton(f"🏢 {m_ad}"[:48], callback_data=f"hatmus_{secim_id}_{idx}"))
            markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{secim_id}"))
            return secim_id, markup, f"*'{firma_aranan}'* için kayıtlı müşteriyi seçin:"
        else:
            gercek_firma = firma_aranan
            musteri_eposta = ""

    satis_kalemleri = []
    detay_satirlar = []

    for _, r in secilen.iterrows():
        tid = int(r["id_num"])
        mevcut_mt = float(r["metre_num"])
        mevcut_kg = float(r["kg_num"])

        if satilacak_mt > 0:
            if satilacak_mt > mevcut_mt + 0.01:
                return None, None, f"⚠️ Top `#{tid}` mevcut metresi ({mevcut_mt:.2f} mt), satılmak istenen metreden ({satilacak_mt:.2f} mt) az."
            sevk_mt = round(satilacak_mt, 2)
            kalan_mt = round(max(0.0, mevcut_mt - sevk_mt), 2)
            sevk_kg = round(mevcut_kg * (sevk_mt / mevcut_mt), 2) if mevcut_mt > 0 else 0.0
            kalan_kg = round(max(0.0, mevcut_kg - sevk_kg), 2)
        else:
            sevk_mt = round(mevcut_mt, 2)
            kalan_mt = 0.0
            sevk_kg = round(mevcut_kg, 2)
            kalan_kg = 0.0

        tamami_mi = kalan_mt <= 0.01
        durum_aciklama = "Tamamı Sevk Edilecek" if tamami_mi else f"Kalan *{kalan_mt:.2f} mt* Hatalı Havuzunda Kalacak"

        satis_kalemleri.append({
            "id": str(tid),
            "renk_no": str(r["renk_no"]),
            "kalite_ad": str(r["kalite_ad"]),
            "renk_adi": str(r["renk_adi"]),
            "barkod": barkod_temizle(r.get("barkod", "")),
            "mevcut_mt": mevcut_mt,
            "sevk_mt": sevk_mt,
            "kalan_mt": kalan_mt,
            "sevk_kg": sevk_kg,
            "kalan_kg": kalan_kg,
            "tamami_mi": tamami_mi,
        })
        detay_satirlar.append(
            f"• Top `#{tid}` — {r['kalite_ad']} ({r['renk_no']} {r['renk_adi']})\n"
            f"  Satılan: *{sevk_mt:.2f} mt* ({sevk_kg:.2f} kg) • _{durum_aciklama}_"
        )

    fis_no = sonraki_fis_no_getir(df_svk)
    toplam_sevk_mt = sum(k["sevk_mt"] for k in satis_kalemleri)
    toplam_sevk_kg = sum(k["sevk_kg"] for k in satis_kalemleri)

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "hatali_satis",
            "firma": gercek_firma,
            "musteri_eposta": musteri_eposta,
            "fis_no": fis_no,
            "ambar": ambar_adi,
            "kalemler": satis_kalemleri,
        }

    ozet = (
        f"⚠️ *HATALI HAVUZU KESİM & SATIŞ ONAYI*\n"
        f"• *Müşteri:* {gercek_firma}\n"
        f"• *Fiş No:* `{fis_no}`\n"
        f"• *Toplam Satış:* *{len(satis_kalemleri)} Parça/Top* • *{toplam_sevk_mt:.2f} mt* • *{toplam_sevk_kg:.2f} kg*\n\n"
        + "\n".join(detay_satirlar)
    )

    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Satışı Onayla & PDF Gönder", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _iade_stok_ekle_hazirla(firma, renk_no, renk_veya_kalite, metreler, hedef_durum="Depoda", raf_no=""):
    gecerli_mt = [round(float(sayi_temizle(m)), 2) for m in (metreler or []) if sayi_temizle(m) > 0]
    if not gecerli_mt:
        return None, None, "⚠️ İade girişi için geçerli metre listesi belirtilmedi."

    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
    hedef_r_no = _tr_buyuk(renk_no)
    k_ad, r_ad = "", ""

    if hedef_r_no and not df_krt.empty:
        esl = df_krt[df_krt["renk_no"].astype(str).str.strip().apply(_tr_buyuk) == hedef_r_no]
        if not esl.empty:
            k_ad = str(esl.iloc[0].get("kalite_ad", "")).strip()
            r_ad = str(esl.iloc[0].get("renk_adi", "")).strip()

    if not k_ad:
        adaylar = _akilli_kartela_adaylari_bul(renk_veya_kalite or hedef_r_no, df_krt, max_aday=1)
        if not adaylar:
            return None, None, f"⚠️ Kartelada '{renk_veya_kalite or hedef_r_no}' ile eşleşen kumaş bulunamadı."
        _, hedef_r_no, k_ad, r_ad, _, _ = adaylar[0]

    gercek_firma = firma.strip()
    if gercek_firma:
        m_adaylar = _akilli_musteri_adaylari_bul(gercek_firma, max_aday=1)
        if m_adaylar and m_adaylar[0][0] >= 0.80:
            gercek_firma = m_adaylar[0][1]

    durum_temiz = "Hatalı" if str(hedef_durum).strip().lower().startswith("hat") else "Depoda"
    toplam_mt = round(sum(gecerli_mt), 2)
    islem_id = uuid.uuid4().hex[:10]

    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "iade_stok_ekle",
            "firma": gercek_firma,
            "renk_no": hedef_r_no,
            "kalite_ad": k_ad,
            "renk_adi": r_ad,
            "metreler": gecerli_mt,
            "durum": durum_temiz,
            "raf_no": _tr_buyuk(raf_no),
        }

    metre_detay = ", ".join(f"{m:.2f}m" for m in gecerli_mt)
    ozet = (
        f"↩️ *MÜŞTERİ İADE GİRİŞ ONAYI*\n"
        f"• *Müşteri:* {gercek_firma or '-'}\n"
        f"• *Kartela:* `{hedef_r_no}` — *{k_ad} {r_ad}*\n"
        f"• *Alınacak Havuz:* {durum_temiz}\n"
        f"• *Miktar:* *{len(gecerli_mt)} Top* • *{toplam_mt:,.2f} mt*\n"
        f"• *Metreler:* `{metre_detay}`"
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ İadeyi Onayla & Kaydet", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _teker_teker_top_listesi_getir(renk_no="", renk_veya_kalite="", top_idleri=None, durum_filtre="Depoda"):
    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar")
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")

    if df_toplar.empty:
        return "Depoda kayıtlı top bulunmuyor."

    hedef_durum = "Hatalı" if str(durum_filtre).strip().lower().startswith("hat") else "Depoda"
    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == hedef_durum].copy()
    if dep.empty:
        return f"{hedef_durum} havuzunda kayıtlı top bulunmuyor."

    dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
    dep["metre_num"] = dep["metre"].apply(sayi_temizle)
    dep["kg_num"] = dep["kg"].apply(sayi_temizle)
    dep["id_num"] = pd.to_numeric(dep["id"], errors="coerce").fillna(0).astype(int)

    if not df_krt.empty:
        df_krt["renk_no"] = df_krt["renk_no"].astype(str).str.strip()
        dep = dep.merge(df_krt[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    else:
        dep["kalite_ad"] = ""
        dep["renk_adi"] = ""

    dep["kalite_ad"] = dep["kalite_ad"].fillna("Tanımsız Kalite").astype(str).str.strip()
    dep["renk_adi"] = dep["renk_adi"].fillna("").astype(str).str.strip()

    hedef_idler = [int(x) for x in (top_idleri or []) if str(x).strip().isdigit()]
    if hedef_idler:
        secilen_df = dep[dep["id_num"].isin(hedef_idler)].copy()
    elif hedef_durum == "Hatalı" and not renk_no and not renk_veya_kalite:
        secilen_df = dep.copy()
    else:
        hedef_r_no = str(renk_no or "").strip()
        if hedef_r_no and hedef_r_no in dep["renk_no"].values:
            secilen_df = dep[dep["renk_no"] == hedef_r_no].copy()
        else:
            adaylar = _akilli_kartela_adaylari_bul(renk_veya_kalite or hedef_r_no, df_krt, dep, max_aday=1)
            if not adaylar:
                return f"'{renk_veya_kalite or hedef_r_no}' için {hedef_durum} havuzunda top bulunamadı."
            secilen_df = dep[dep["renk_no"] == adaylar[0][1]].copy()

    if secilen_df.empty:
        return f"Eşleşen {hedef_durum.lower()} top bulunamadı."

    secilen_df = secilen_df.sort_values("id_num", ascending=True)
    ilk = secilen_df.iloc[0]
    baslik_adi = (
        f"{ilk['kalite_ad']} — `{ilk['renk_no']}` {ilk['renk_adi']}"
        if secilen_df["renk_no"].nunique() == 1
        else (f"⚠️ {hedef_durum} Havuzu Top Listesi" if hedef_durum == "Hatalı" else (renk_veya_kalite or "Seçili Toplar"))
    )
    baslik = (
        f"📋 *{baslik_adi}*\n"
        f"Toplam: *{len(secilen_df)} Top* • *{float(secilen_df['metre_num'].sum()):,.2f} mt* • *{float(secilen_df['kg_num'].sum()):,.2f} kg*\n"
        f"────────────────────\n"
    )

    satirlar = []
    for idx, (_, r) in enumerate(secilen_df.iterrows(), start=1):
        bk = barkod_temizle(r.get("barkod", ""))
        raf = str(r.get("raf_no", "")).strip()
        giris = str(r.get("ekleme_tarihi", "")).strip()
        not_s = str(r.get("konum_notu", "")).strip()
        ekler = []
        if secilen_df["renk_no"].nunique() > 1:
            ekler.append(f"{r['kalite_ad']} {r['renk_no']} {r['renk_adi']}".strip())
        if float(r["kg_num"]) > 0:
            ekler.append(f"{float(r['kg_num']):.2f} kg")
        if bk:
            ekler.append(f"Brk:{bk}")
        if raf:
            ekler.append(f"Raf:{raf}")
        if not_s and hedef_durum == "Hatalı":
            ekler.append(not_s)
        elif giris:
            ekler.append(f"Giriş:{giris.split(' ')[0]}")
        ek_str = f" _({', '.join(ekler)})_" if ekler else ""
        satirlar.append(f"{idx}. Top `#{int(r['id_num'])}` — *{float(r['metre_num']):.2f} mt*{ek_str}")

    return baslik + "\n".join(satirlar)


def _stok_ozeti_hesapla(arama_metni=""):
    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar")
    df_kartela = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")

    if df_toplar.empty:
        return "Depoda kayıtlı top bulunmuyor.", None

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return "Depoda hazır stok bulunmuyor.", None

    dep["renk_no"] = dep["renk_no"].astype(str).str.strip()
    dep["metre_num"] = dep["metre"].apply(sayi_temizle)

    if not df_kartela.empty:
        df_kartela["renk_no"] = df_kartela["renk_no"].astype(str).str.strip()
        dep = dep.merge(df_kartela[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    else:
        dep["kalite_ad"] = ""
        dep["renk_adi"] = ""

    dep["kalite_ad"] = dep["kalite_ad"].fillna("Tanımsız Kalite").astype(str).str.strip()
    dep["renk_adi"] = dep["renk_adi"].fillna("").astype(str).str.strip()

    q = _metin_normalize_tr(arama_metni)
    if q and q not in ("tumu", "hepsi", "ozet", "stok", "stoklar"):
        for k in [w for w in q.split() if w]:
            if dep.empty:
                break
            m1 = dep["kalite_ad"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
            m2 = dep["renk_no"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
            m3 = dep["renk_adi"].apply(lambda x: k in _metin_normalize_tr(x)).astype(bool)
            dep = dep[m1 | m2 | m3]

    if dep.empty:
        return f"'{arama_metni}' için depoda hazır stok bulunamadı.", None

    grp = dep.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False).agg(
        top_sayisi=("id", "count"),
        toplam_mt=("metre_num", "sum"),
    ).sort_values(by=["kalite_ad", "renk_no"])

    baslik = f"📦 *ANLIK DEPO STOĞU* ({arama_metni.strip() or 'Tümü'})\n"
    baslik += f"Toplam: *{int(grp['top_sayisi'].sum())} Top* • *{float(grp['toplam_mt'].sum()):,.2f} mt*\n"
    baslik += "────────────────────\n"
    satirlar = [
        f"• *{r['kalite_ad']}* — `{r['renk_no']} {r['renk_adi']}`: *{int(r['top_sayisi'])} Top* ({float(r['toplam_mt']):,.2f} mt)"
        for _, r in grp.head(35).iterrows()
    ]
    return baslik + "\n".join(satirlar), None


def _sevkiyat_hazirla_akilli(
    firma_aranan,
    renk_veya_kalite,
    istenen_adet,
    ambar_adi="",
    zorunlu_renk_no=None,
    zorunlu_firma_adi=None,
    zorunlu_top_idleri=None,
):
    hedef_idler = [int(x) for x in (zorunlu_top_idleri or []) if str(x).strip().isdigit()]

    if (not firma_aranan and not zorunlu_firma_adi) or (not hedef_idler and not renk_veya_kalite and not zorunlu_renk_no and istenen_adet <= 0):
        return None, None, "⚠️ Sevkiyat için müşteri adı ve sevk edilecek kumaş/top bilgisini belirtin."

    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
    df_kartela = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
    df_sevkiyat = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat", taze=True)

    dep = df_toplar[df_toplar["durum"].astype(str).str.strip() == "Depoda"].copy()
    if dep.empty:
        return None, None, "Depoda sevk edilecek hazır top bulunmuyor."

    dep["id_num"] = pd.to_numeric(dep["id"], errors="coerce").fillna(0).astype(int)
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

    if zorunlu_firma_adi:
        gercek_firma = zorunlu_firma_adi
        tum_m = _tum_musteri_kayitlarini_getir()
        musteri_eposta = next((m[1] for m in tum_m if m[0] == zorunlu_firma_adi), "")
    else:
        musteri_adaylari = _akilli_musteri_adaylari_bul(firma_aranan, max_aday=4)
        if musteri_adaylari and musteri_adaylari[0][0] >= 0.85:
            gercek_firma = musteri_adaylari[0][1]
            musteri_eposta = musteri_adaylari[0][2]
        elif musteri_adaylari:
            secim_id = uuid.uuid4().hex[:10]
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[secim_id] = {
                    "tip": "sevk_musteri_secim",
                    "renk_veya_kalite": renk_veya_kalite,
                    "zorunlu_renk_no": zorunlu_renk_no,
                    "zorunlu_top_idleri": hedef_idler,
                    "adet": istenen_adet,
                    "ambar": ambar_adi,
                    "adaylar": [m[1] for m in musteri_adaylari],
                }
            markup = types.InlineKeyboardMarkup()
            for idx, (_, m_ad, _) in enumerate(musteri_adaylari):
                markup.row(types.InlineKeyboardButton(f"🏢 {m_ad}"[:48], callback_data=f"svkmus_{secim_id}_{idx}"))
            markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{secim_id}"))
            return secim_id, markup, f"*'{firma_aranan}'* için kayıtlı müşteriyi seçin:"
        else:
            gercek_firma = firma_aranan
            musteri_eposta = ""

    if hedef_idler:
        secilen_df = dep[dep["id_num"].isin(hedef_idler)].sort_values(by="id_num").copy()
        if secilen_df.empty:
            return None, None, f"Belirtilen top ID'leri ({hedef_idler}) depoda hazır durumda bulunamadı."
    else:
        hedef_r_no = str(zorunlu_renk_no or "").strip()
        if hedef_r_no and hedef_r_no in dep["renk_no"].values:
            aday_toplar = dep[dep["renk_no"] == hedef_r_no].copy()
        else:
            aday_kartelalar = _akilli_kartela_adaylari_bul(renk_veya_kalite or hedef_r_no, df_kartela, dep, max_aday=5)
            if not aday_kartelalar:
                return None, None, f"Kartelada veya depoda *'{renk_veya_kalite}'* ile eşleşen kumaş bulunamadı."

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
                    markup.row(types.InlineKeyboardButton(lbl, callback_data=f"svksec_{secim_id}_{r_no}"))
                markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{secim_id}"))
                return (
                    secim_id,
                    markup,
                    f"*'{renk_veya_kalite}'* için birden fazla kartela eşleşti. *{gercek_firma}* sevkiyatı için seçim yapın:",
                )

            secili_r_no = aday_kartelalar[0][1]
            aday_toplar = dep[dep["renk_no"] == secili_r_no].copy()

        if aday_toplar.empty:
            return None, None, "Seçilen renkte depoda hazır top bulunmuyor."

        aday_toplar = aday_toplar.sort_values(by="id_num")
        if istenen_adet <= 0:
            istenen_adet = len(aday_toplar)

        if len(aday_toplar) < istenen_adet:
            return None, None, f"Depoda bu renkten *{len(aday_toplar)} Top* mevcut (talep edilen: *{istenen_adet} Top*)."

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

    detay_satirlar = [
        f"• Top `#{int(r['id_num'])}` — {r['kalite_ad']} ({r['renk_no']} {r['renk_adi']}) • *{float(r['metre_num']):.2f} mt*"
        for _, r in secilen_df.iterrows()
    ]
    ozet = (
        f"🚚 *SEVKİYAT ONAYI*\n"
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


def _top_guncelleme_onay_hazirla(aksiyon, top_idleri, dusulecek_mt=0.0, raf_no="", aciklama=""):
    hedef_set = {str(int(x)) for x in (top_idleri or []) if str(x).strip().isdigit()}
    if not hedef_set:
        return None, None, "⚠️ İşlem yapılacak geçerli Top ID bulunamadı."

    df_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
    if df_toplar.empty:
        return None, None, "Veritabanında top kaydı bulunamadı."

    df_toplar["id_str"] = df_toplar["id"].astype(str).str.strip()
    eslesen = df_toplar[df_toplar["id_str"].isin(hedef_set)].copy()
    if eslesen.empty:
        return None, None, f"Belirtilen Top ID ({', '.join(sorted(hedef_set))}) veritabanında bulunamadı."

    baslik_harita = {
        "numune_dus": "✂️ NUMUNE / FİRE DÜŞÜM ONAYI",
        "hatali_ayir": "⚠️ HATALI HAVUZUNA AYIRMA ONAYI",
        "saglam_al": "✅ SAĞLAM STOĞA ALMA ONAYI",
        "raf_guncelle": "📍 RAF GÜNCELLEME ONAYI",
    }

    onizleme_satirlari = []
    for _, r in eslesen.iterrows():
        tid = str(r["id_str"])
        eski_mt = sayi_temizle(r.get("metre", 0))
        r_no = str(r.get("renk_no", "")).strip()
        if aksiyon == "numune_dus":
            if dusulecek_mt <= 0 or dusulecek_mt > eski_mt:
                return None, None, f"⚠️ Top `#{tid}` mevcut metresi ({eski_mt:.2f} mt), düşülmek istenen metreden ({dusulecek_mt:.2f} mt) küçük veya geçersiz."
            kalan_mt = round(max(0.0, eski_mt - dusulecek_mt), 2)
            onizleme_satirlari.append(f"• Top `#{tid}` (`{r_no}`): {eski_mt:.2f} mt → *{kalan_mt:.2f} mt*")
        elif aksiyon == "hatali_ayir":
            onizleme_satirlari.append(f"• Top `#{tid}` (`{r_no}`, {eski_mt:.2f} mt) → *Hatalı Havuzu*")
        elif aksiyon == "saglam_al":
            onizleme_satirlari.append(f"• Top `#{tid}` (`{r_no}`, {eski_mt:.2f} mt) → *Depoda (Sağlam)*")
        elif aksiyon == "raf_guncelle":
            onizleme_satirlari.append(f"• Top `#{tid}` (`{r_no}`, {eski_mt:.2f} mt) → Raf: *{_tr_buyuk(raf_no)}*")

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "top_guncelleme",
            "alt_aksiyon": aksiyon,
            "top_idleri": list(hedef_set),
            "dusulecek_mt": dusulecek_mt,
            "raf_no": raf_no,
            "aciklama": aciklama,
        }

    ozet = (
        f"*{baslik_harita.get(aksiyon, 'İŞLEM ONAYI')}*\n"
        + "\n".join(onizleme_satirlari)
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Onayla & Uygula", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _top_guncelleme_islem_yap(aksiyon, top_idleri, dusulecek_mt=0.0, raf_no="", aciklama="", kullanici_adi="Telegram"):
    hedef_set = {str(int(x)) for x in (top_idleri or []) if str(x).strip().isdigit()}
    if not hedef_set:
        return "⚠️ İşlem yapılacak geçerli Top ID bulunamadı."

    toplar_baslik_kontrol()
    tum_satirlar = ws_toplar.get_all_values()
    if len(tum_satirlar) <= 1:
        return "Veritabanında top kaydı bulunamadı."

    baslik = tum_satirlar[0]
    for k in TOPLAR_KOLONLARI:
        if k not in baslik:
            baslik.append(k)

    idx_id = baslik.index("id")
    idx_mt = baslik.index("metre")
    idx_kg = baslik.index("kg")
    idx_durum = baslik.index("durum")
    idx_raf = baslik.index("raf_no")
    idx_not = baslik.index("konum_notu")

    tarih_kisa = _tr_simdi().strftime("%d.%m.%Y")
    guncel_satirlar = [baslik]
    islenen_bilgi = []

    for r in tum_satirlar[1:]:
        r_tam = r + [""] * (len(baslik) - len(r))
        tid = str(r_tam[idx_id]).strip()
        if tid in hedef_set:
            eski_mt = sayi_temizle(r_tam[idx_mt])
            eski_kg = sayi_temizle(r_tam[idx_kg])
            eski_not = str(r_tam[idx_not]).strip()

            if aksiyon == "numune_dus":
                if dusulecek_mt <= 0 or dusulecek_mt > eski_mt:
                    return f"⚠️ Top #{tid} mevcut metresi ({eski_mt:.2f} mt) geçersiz düşüm miktarı ({dusulecek_mt:.2f} mt) ile uyumsuz."
                kalan_mt = round(max(0.0, eski_mt - dusulecek_mt), 2)
                kalan_kg = round(eski_kg * (kalan_mt / eski_mt), 2) if eski_mt > 0 else 0.0
                if kalan_mt <= 0.01:
                    r_tam[idx_mt] = tr_sayi_yaz(0.0)
                    r_tam[idx_kg] = tr_sayi_yaz(0.0)
                    r_tam[idx_durum] = "Sevk Edildi"
                else:
                    r_tam[idx_mt] = tr_sayi_yaz(kalan_mt)
                    r_tam[idx_kg] = tr_sayi_yaz(kalan_kg)
                not_ek = f"[{tarih_kisa} Numune/Fire (-{dusulecek_mt:.2f} mt): {aciklama or 'Telegram'} - {kullanici_adi}]"
                r_tam[idx_not] = f"{eski_not} | {not_ek}".strip(" |")
                islenen_bilgi.append(f"Top `#{tid}`: {eski_mt:.2f} mt → *{kalan_mt:.2f} mt*")

            elif aksiyon == "hatali_ayir":
                r_tam[idx_durum] = "Hatalı"
                if raf_no:
                    r_tam[idx_raf] = metin_hucre_temizle(_tr_buyuk(raf_no))
                not_ek = f"[{tarih_kisa} Hatalı Ayrıldı: {aciklama or 'Kalite kontrol'} - {kullanici_adi}]"
                r_tam[idx_not] = f"{eski_not} | {not_ek}".strip(" |")
                islenen_bilgi.append(f"Top `#{tid}` ({eski_mt:.2f} mt) → Hatalı Havuzu")

            elif aksiyon == "saglam_al":
                r_tam[idx_durum] = "Depoda"
                if raf_no:
                    r_tam[idx_raf] = metin_hucre_temizle(_tr_buyuk(raf_no))
                not_ek = f"[{tarih_kisa} Sağlam Stoğa Alındı - {kullanici_adi}]"
                r_tam[idx_not] = f"{eski_not} | {not_ek}".strip(" |")
                islenen_bilgi.append(f"Top `#{tid}` ({eski_mt:.2f} mt) → Depoda")

            elif aksiyon == "raf_guncelle":
                raf_buyuk = _tr_buyuk(raf_no)
                r_tam[idx_raf] = metin_hucre_temizle(raf_buyuk)
                islenen_bilgi.append(f"Top `#{tid}` → Raf: *{raf_buyuk}*")

        guncel_satirlar.append(r_tam[:len(baslik)])

    if not islenen_bilgi:
        return "Belirtilen Top ID veritabanında bulunamadı."

    ws_toplar.clear()
    ws_toplar.update("A1", guncel_satirlar, value_input_option="USER_ENTERED")
    _cache_temizle("toplar")
    return "✅ *İşlem Tamamlandı:*\n" + "\n".join(f"• {b}" for b in islenen_bilgi)


def _musteri_ekle_onay_hazirla(firma, telefon="", eposta="", adres=""):
    if not firma.strip():
        return None, None, "⚠️ Müşteri/Firma adı belirtilmedi."
    mevcut = _tum_musteri_kayitlarini_getir(taze=True)
    if any(_metin_normalize_tr(m[0]) == _metin_normalize_tr(firma) for m in mevcut):
        return None, None, f"ℹ️ *{firma.strip()}* sistemde zaten kayıtlı."

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "musteri_ekle",
            "firma": firma.strip(),
            "telefon": telefon.strip(),
            "eposta": eposta.strip(),
            "adres": adres.strip(),
        }
    ozet = (
        f"🏢 *YENİ MÜŞTERİ / CARİ EKLEME ONAYI*\n"
        f"• *Firma:* *{firma.strip()}*\n"
        f"• *Telefon:* {telefon.strip() or '-'}\n"
        f"• *E-Posta:* {eposta.strip() or '-'}\n"
        f"• *Adres:* {adres.strip() or '-'}"
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Cariyi Kaydet", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _kartela_ekle_onay_hazirla(renk_no, kalite_ad, renk_adi=""):
    r_no_b = _tr_buyuk(renk_no)
    k_ad_b = _tr_buyuk(kalite_ad)
    r_ad_b = _tr_buyuk(renk_adi)
    if not r_no_b or not k_ad_b:
        return None, None, "⚠️ Renk No ve Kalite Adı gereklidir."
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela", taze=True)
    if not df_krt.empty and r_no_b in df_krt["renk_no"].astype(str).str.strip().apply(_tr_buyuk).values:
        return None, None, f"ℹ️ `{r_no_b}` kartela kodu sistemde zaten kayıtlı."

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "kartela_ekle",
            "renk_no": r_no_b,
            "kalite_ad": k_ad_b,
            "renk_adi": r_ad_b,
        }
    ozet = (
        f"🎨 *YENİ KARTELA RENGİ ONAYI*\n"
        f"• *Renk No:* `{r_no_b}`\n"
        f"• *Kalite:* *{k_ad_b}*\n"
        f"• *Renk Adı:* *{r_ad_b or '-'}*"
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ Kartelaya Ekle", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _sevkiyat_iptal_onay_hazirla(fis_no):
    if not fis_no.strip():
        return None, None, "⚠️ İptal edilecek Fiş No belirtilmedi."
    hedef_fis = fis_no.strip().upper()
    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat", taze=True)
    if df_svk.empty:
        return None, None, "Sevkiyat kaydı bulunamadı."

    eslesen = df_svk[df_svk["fis_no"].astype(str).str.strip().str.upper() == hedef_fis]
    if eslesen.empty:
        return None, None, f"`{fis_no}` numaralı sevkiyat fişi bulunamadı."

    firma_kol = _svk_firma_kolonu_bul(eslesen)
    firma_adi = str(eslesen.iloc[0].get(firma_kol, "")).strip()
    toplam_mt = float(eslesen["metre"].apply(sayi_temizle).sum())

    islem_id = uuid.uuid4().hex[:10]
    with _ISLEM_KILIDI:
        _BEKLEYEN_ISLEMLER[islem_id] = {
            "tip": "sevkiyat_iptal",
            "fis_no": hedef_fis,
        }
    ozet = (
        f"🚨 *SEVKİYAT FİŞİ İPTAL ONAYI*\n"
        f"• *Fiş No:* `{hedef_fis}`\n"
        f"• *Müşteri:* {firma_adi}\n"
        f"• *İade Alınacak:* *{len(eslesen)} Top* • *{toplam_mt:,.2f} mt*\n\n"
        f"Onayladığınızda fiş silinecek ve toplar tekrar *Depoda* durumuna alınacaktır."
    )
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("✅ İptali Onayla", callback_data=f"onay_{islem_id}"),
        types.InlineKeyboardButton("❌ Vazgeç", callback_data=f"iptal_{islem_id}"),
    )
    return islem_id, markup, ozet


def _sevkiyat_iptal_bot(fis_no):
    if not fis_no.strip():
        return "⚠️ İptal edilecek Fiş No belirtilmedi."
    hedef_fis = fis_no.strip().upper()
    svk_satirlar = ws_sevkiyat.get_all_values()
    if len(svk_satirlar) <= 1:
        return "Sevkiyat kaydı bulunamadı."

    baslik = svk_satirlar[0]
    idx_fis = baslik.index("fis_no") if "fis_no" in baslik else 1
    idx_top = baslik.index("top_id") if "top_id" in baslik else 7

    kalan_svk = [baslik]
    geri_alinacak_idler = set()
    silinen_sayac = 0

    for r in svk_satirlar[1:]:
        f_val = str(r[idx_fis]).strip().upper() if len(r) > idx_fis else ""
        if f_val == hedef_fis:
            silinen_sayac += 1
            if len(r) > idx_top and str(r[idx_top]).strip():
                geri_alinacak_idler.add(str(r[idx_top]).strip())
        else:
            kalan_svk.append(r)

    if silinen_sayac == 0:
        return f"`{fis_no}` numaralı sevkiyat fişi bulunamadı."

    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", kalan_svk, value_input_option="USER_ENTERED")

    if geri_alinacak_idler:
        tum_idler = ws_toplar.col_values(1)
        hucreler = []
        for tid in geri_alinacak_idler:
            if tid in tum_idler:
                satir_no = tum_idler.index(tid) + 1
                hucreler.append(gspread.Cell(satir_no, 7, "Depoda"))
        if hucreler:
            ws_toplar.update_cells(hucreler, value_input_option="USER_ENTERED")

    _cache_temizle()
    return f"✅ *Sevkiyat İptal Edildi:* `{fis_no}` ({silinen_sayac} top tekrar depoya alındı)."


def _gecmis_fis_pdf_getir(fis_no):
    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat")
    df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
    df_top = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar")

    if df_svk.empty or not fis_no:
        return None, None, "Belirtilen fiş numarası bulunamadı."

    eslesen = df_svk[df_svk["fis_no"].astype(str).str.strip().str.upper() == str(fis_no).strip().upper()].copy()
    if eslesen.empty:
        return None, None, f"`{fis_no}` numaralı sevkiyat fişi bulunamadı."

    firma_kol = _svk_firma_kolonu_bul(eslesen)
    krt_map = {}
    if not df_krt.empty:
        for _, r in df_krt.iterrows():
            krt_map[str(r["renk_no"]).strip()] = (str(r.get("kalite_ad", "")).strip(), str(r.get("renk_adi", "")).strip())

    brk_map = {}
    if not df_top.empty and "barkod" in df_top.columns:
        for _, r in df_top.iterrows():
            brk_map[str(r["id"]).strip()] = barkod_temizle(r.get("barkod", ""))

    pdf_satirlar = []
    for _, r in eslesen.iterrows():
        r_no = str(r.get("renk_no", "")).strip()
        k_ad, r_ad = krt_map.get(r_no, ("", ""))
        tid = str(r.get("top_id", "")).strip()
        pdf_satirlar.append({
            "Barkod": brk_map.get(tid, ""),
            "Kalite Adı": k_ad,
            "Renk No": r_no,
            "Renk Adı": r_ad,
            "Metre (mt)": abs(sayi_temizle(r.get("metre", 0))),
            "Kilo (kg)": abs(sayi_temizle(r.get("kg", 0))),
        })

    firma = str(eslesen.iloc[0].get(firma_kol, "")).strip()
    tarih = str(eslesen.iloc[0].get("tarih", "")).strip()
    ceki_df = pd.DataFrame(pdf_satirlar)
    pdf_bytes = pdf_olustur(ceki_df, fis_no, firma, tarih)
    guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma]).strip()
    dosya_adi = f"Ceki_Listesi_{fis_no}_{guvenli_f}.pdf"
    return dosya_adi, pdf_bytes, f"📄 *{firma}* — Çeki Listesi (`{fis_no}`)"


def _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem):
    toplam_mt = sum(sayi_temizle(t.get("metre", 0)) for t in islem["toplar"])
    toplam_kg = sum(sayi_temizle(t.get("kg", 0)) for t in islem["toplar"])

    top_onizleme = []
    for idx, t in enumerate(islem["toplar"][:12], start=1):
        mt_v = sayi_temizle(t.get("metre", 0))
        kg_v = sayi_temizle(t.get("kg", 0))
        kg_ek = f" / {kg_v:.2f}kg" if kg_v > 0 else ""
        top_onizleme.append(f"{idx}. `{mt_v:.2f}m{kg_ek}`")
    if len(islem["toplar"]) > 12:
        top_onizleme.append(f"_...ve +{len(islem['toplar']) - 12} top daha_")

    markup = types.InlineKeyboardMarkup()
    if islem.get("renk_no"):
        renk_etiket = f"{islem['renk_no']} — {islem.get('kartela_kalite', islem.get('kumas', ''))} {islem.get('kartela_renk_adi', '')}".strip()
        oneri_etiketi = "💡 *Kartela Önerisi:* " if islem.get("akilli_oneri") else "✅ *Eşleşen Kartela:* "
        durum_satiri = f"{oneri_etiketi}`{renk_etiket}`"
        markup.row(types.InlineKeyboardButton("✅ Bu Renkle Stoğa Ekle", callback_data=f"onay_{islem_id}"))
        markup.row(
            types.InlineKeyboardButton("🔄 Başka Kartela Seç", callback_data=f"renksec_{islem_id}"),
            types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{islem_id}"),
        )
        markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"))
    else:
        durum_satiri = "⚠️ Boyahane renk kodu kayıtlı değil. Kartela seçin veya yeni açın:"
        markup.row(
            types.InlineKeyboardButton("📋 Mevcut Karteladan Seç", callback_data=f"renksec_{islem_id}"),
            types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{islem_id}"),
        )
        markup.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{islem_id}"))

    ozet = (
        f"📋 *BOYAHANE FİŞİ OKUNDU (ONAY BEKLİYOR)*\n"
        f"• *Boyahane:* {islem['boyahane']}\n"
        f"• *Kumaş / Kod:* {islem.get('kumas') or '-'} / `{islem.get('b_kod') or '-'}`\n"
        f"• *Miktar:* *{len(islem['toplar'])} Top* • *{toplam_mt:.2f} mt* • *{toplam_kg:.2f} kg*\n"
        f"• *Okunan Toplar:* {', '.join(top_onizleme)}\n\n"
        f"{durum_satiri}"
    )
    return ozet, markup


def _uzun_mesaj_gonder(bot, chat_id, edit_msg_id, metin, reply_markup=None, motor=""):
    if motor == "DeepSeek":
        metin = f"{metin}\n\n_⚡ DeepSeek_"
    elif motor == "Gemini":
        metin = f"{metin}\n\n_✨ Gemini_"

    if len(metin) <= 3900:
        bot.edit_message_text(metin, chat_id=chat_id, message_id=edit_msg_id, reply_markup=reply_markup)
        return

    satirlar = metin.split("\n")
    parcalar = []
    mevcut = ""
    for s in satirlar:
        if len(mevcut) + len(s) + 1 > 3800:
            parcalar.append(mevcut)
            mevcut = s
        else:
            mevcut = (mevcut + "\n" + s) if mevcut else s
    if mevcut:
        parcalar.append(mevcut)

    bot.edit_message_text(parcalar[0], chat_id=chat_id, message_id=edit_msg_id)
    for idx, p in enumerate(parcalar[1:], start=1):
        rm = reply_markup if idx == len(parcalar) - 1 else None
        bot.send_message(chat_id, p, reply_markup=rm)


def _bot_dongusu_calistir(bot_token, yetkili_idler):
    bot = telebot.TeleBot(bot_token, parse_mode="Markdown", threaded=True, num_threads=4)

    def yetkili_mi(message):
        uid = message.from_user.id if message.from_user else None
        return bool(yetkili_idler and uid in yetkili_idler)

    @bot.message_handler(commands=["start", "help", "yardim"])
    def cmd_start(message):
        if not yetkili_mi(message):
            bot.reply_to(message, f"⛔ Yetkisiz erişim. Telegram ID: `{message.from_user.id}`")
            return
        yardim = (
            "🧵 *Haccar Tekstil Akıllı ERP Depo & Sevkiyat Asistanı*\n\n"
            "*1. Onaylı İşlem & Tek Tuşla Geri Alma:*\n"
            "• Tüm stok ekleme, fiş okuma, sevkiyat ve güncelleme işlemlerinde önce *Onay Butonu* çıkar.\n"
            "• Yanlış bir işlem yapıldığında mesaj altındaki *↩️ Son İşlemi Geri Al* tuşuna basabilir veya `/gerial` yazabilirsiniz.\n\n"
            "*2. Seri Depo Sayımı:*\n"
            "• `sayım aç: 5321 SÜPER TAFTA SİYAH | RAF A1`\n"
            "• Ardından metreleri yazın/okuyun: `52.4, 48, 55.2, 60.1` • Bitince: `sayım kapat`\n\n"
            "*3. Doğal Dil Depo & Sevkiyat:*\n"
            "• _\"5321 siyaha 48.5, 52, 49.2 ekle\"_\n"
            "• _\"Genç Ümit'e 4 top siyah süper tafta çıkalım\"_\n"
            "• `/yenile` — Google Sheets önbelleğini sıfırlar"
        )
        bot.reply_to(message, yardim)

    @bot.message_handler(commands=["gerial", "geri_al", "undo"])
    def cmd_gerial(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "⏳ Son işlem geri alınıyor...")
        sonuc = _yedekten_geri_yukle(user_id=message.from_user.id)
        bot.edit_message_text(sonuc, chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.message_handler(commands=["yenile", "tazele"])
    def cmd_yenile(message):
        if not yetkili_mi(message):
            return
        _cache_temizle()
        bot.reply_to(message, "🔄 Veritabanı önbelleği sıfırlandı; canlı tablo okunacak.")

    @bot.message_handler(commands=["stok"])
    def cmd_stok(message):
        if not yetkili_mi(message):
            return
        aranan = message.text.replace("/stok", "", 1).strip()
        bekle = bot.reply_to(message, "⏳ Sorgulanıyor...")
        yanit, markup = _stok_ozeti_hesapla(aranan)
        _uzun_mesaj_gonder(bot, message.chat.id, bekle.message_id, yanit, reply_markup=markup)

    def _dogaclama_yanit_isle(message, bekle_msg, cozum, sesli_mi=False):
        uid = message.from_user.id
        motor = str(cozum.get("_motor", "")).strip()
        transkript = str(cozum.get("transkript", "")).strip()
        aksiyon = str(cozum.get("aksiyon", "yanit_ver")).strip().lower()
        baslik_prefix = f"🗣️ _\"{transkript}\"_\n\n" if (sesli_mi and transkript) else ""
        kullanici_adi = f"Telegram ({message.from_user.first_name or 'Emir'})"

        if aksiyon == "son_islemi_geri_al":
            sonuc = _yedekten_geri_yukle(user_id=uid)
            _sohbet_gecmisi_ekle(uid, "Asistan", sonuc)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + sonuc, motor=motor)
            return

        if aksiyon == "stok_ekle":
            renk_no = str(cozum.get("renk_no", "")).strip()
            renk_k = str(cozum.get("renk_veya_kalite") or f"{cozum.get('kalite_ad', '')} {cozum.get('renk_adi', '')}").strip()
            metreler = cozum.get("yeni_metreler") or []
            hedef_durum = str(cozum.get("hedef_durum", "Depoda")).strip()
            raf_no = str(cozum.get("raf_no", "")).strip()
            aciklama = str(cozum.get("aciklama", "")).strip()
            _, markup, mesaj_metni = _manuel_stok_ekle_hazirla(
                renk_no=renk_no,
                renk_veya_kalite=renk_k,
                metreler=metreler,
                hedef_durum=hedef_durum,
                raf_no=raf_no,
                aciklama=aciklama,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "sayim_baslat":
            sonuc = _sayim_oturumu_baslat(
                user_id=uid,
                renk_no=str(cozum.get("renk_no", "")).strip(),
                kalite_ad=str(cozum.get("kalite_ad", "")).strip(),
                renk_adi=str(cozum.get("renk_adi", "")).strip(),
                renk_veya_kalite=str(cozum.get("renk_veya_kalite", "")).strip(),
                raf_no=str(cozum.get("raf_no", "")).strip(),
                durum=str(cozum.get("hedef_durum", "Depoda")).strip(),
            )
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + sonuc, motor=motor)
            return

        if aksiyon == "hafiza_ogren":
            kural = str(cozum.get("kural_notu") or cozum.get("yanit_metni") or transkript).strip()
            kat = str(cozum.get("kategori", "İşletme Jargonu")).strip()
            sonuc = _kalici_hafiza_ekle(kural, kategori=kat, ekleyen=kullanici_adi)
            _sohbet_gecmisi_ekle(uid, "Asistan", sonuc)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + sonuc, motor=motor)
            return

        if aksiyon == "musteri_mutabakat":
            firma = str(cozum.get("firma", "")).strip()
            donem = str(cozum.get("donem_ay", "")).strip()
            kumas_filtre = str(
                cozum.get("arama_filtre")
                or cozum.get("renk_no")
                or cozum.get("renk_veya_kalite")
                or ""
            ).strip()
            rapor_metni = _musteri_mutabakat_raporu_getir(
                firma_sorgu=firma,
                donem_ay=donem,
                kumas_filtre=kumas_filtre,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", rapor_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + rapor_metni, motor=motor)
            return

        if aksiyon == "hazir_stok_gorseli":
            filtre = str(cozum.get("arama_filtre", "")).strip()
            haric = str(cozum.get("haric_filtre", "")).strip()
            img_bytes, bilgi = _hazir_stok_gorseli_uret(kalite_filtre=filtre, haric_filtre=haric)
            _sohbet_gecmisi_ekle(uid, "Asistan", bilgi)
            if img_bytes:
                tarih_dosya = _tr_simdi().strftime("%Y%m%d")
                imza = f"\n\n_⚡ {motor}_" if motor == "DeepSeek" else (f"\n\n_✨ {motor}_" if motor == "Gemini" else "")
                bot.edit_message_text(baslik_prefix + bilgi + imza, chat_id=message.chat.id, message_id=bekle_msg.message_id)
                bot.send_photo(message.chat.id, photo=(f"Haccar_Tekstil_Hazir_Stok_{tarih_dosya}.png", img_bytes))
            else:
                _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + bilgi, motor=motor)
            return

        if aksiyon == "hatali_satis":
            firma = str(cozum.get("firma", "")).strip()
            top_idleri = cozum.get("top_idleri") or []
            satilacak_mt = float(cozum.get("satilacak_metre") or 0.0)
            ambar = str(cozum.get("ambar", "")).strip()
            _, markup, mesaj_metni = _hatali_satis_hazirla(
                firma_aranan=firma,
                top_idleri=top_idleri,
                satilacak_mt=satilacak_mt,
                ambar_adi=ambar,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "iade_stok_ekle":
            firma = str(cozum.get("firma", "")).strip()
            renk_no = str(cozum.get("renk_no", "")).strip()
            renk_k = str(cozum.get("renk_veya_kalite", "")).strip() or renk_no
            metreler = cozum.get("yeni_metreler") or []
            hedef_durum = str(cozum.get("hedef_durum", "Depoda")).strip()
            raf_no = str(cozum.get("raf_no", "")).strip()
            _, markup, mesaj_metni = _iade_stok_ekle_hazirla(
                firma=firma,
                renk_no=renk_no,
                renk_veya_kalite=renk_k,
                metreler=metreler,
                hedef_durum=hedef_durum,
                raf_no=raf_no,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "musteri_listesi":
            filtre = str(cozum.get("arama_filtre", "")).strip()
            liste_metni = _gercek_musteri_listesi_getir(arama=filtre)
            _sohbet_gecmisi_ekle(uid, "Asistan", liste_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + liste_metni, motor=motor)
            return

        if aksiyon == "musteri_ekle":
            _, markup, mesaj_metni = _musteri_ekle_onay_hazirla(
                str(cozum.get("firma", "")),
                str(cozum.get("telefon", "")),
                str(cozum.get("eposta", "")),
                str(cozum.get("adres", "")),
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "kartela_ekle":
            _, markup, mesaj_metni = _kartela_ekle_onay_hazirla(
                str(cozum.get("renk_no", "")),
                str(cozum.get("kalite_ad", "")),
                str(cozum.get("renk_adi", "")),
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "sevkiyat_iptal":
            _, markup, mesaj_metni = _sevkiyat_iptal_onay_hazirla(str(cozum.get("fis_no", "")))
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "top_listesi":
            renk_no = str(cozum.get("renk_no", "")).strip()
            renk_k = str(cozum.get("renk_veya_kalite", "")).strip()
            top_idleri = cozum.get("top_idleri") or []
            durum_f = str(cozum.get("hedef_durum", "Depoda")).strip()
            if "hatal" in _metin_normalize_tr(f"{transkript} {renk_k}"):
                durum_f = "Hatalı"
            liste_metni = _teker_teker_top_listesi_getir(
                renk_no=renk_no,
                renk_veya_kalite=renk_k,
                top_idleri=top_idleri,
                durum_filtre=durum_f,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", liste_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + liste_metni, motor=motor)
            return

        if aksiyon == "sevkiyat_hazirla":
            firma = str(cozum.get("firma", "")).strip()
            renk_no = str(cozum.get("renk_no", "")).strip()
            renk_k = str(cozum.get("renk_veya_kalite", "")).strip() or renk_no
            top_idleri = cozum.get("top_idleri") or []
            adet = int(cozum.get("adet") or 0)
            ambar = str(cozum.get("ambar", "")).strip()

            _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(
                firma,
                renk_k,
                adet,
                ambar,
                zorunlu_renk_no=renk_no or None,
                zorunlu_top_idleri=top_idleri,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon in ("numune_dus", "hatali_ayir", "saglam_al", "raf_guncelle"):
            top_idleri = cozum.get("top_idleri") or []
            dusulecek_mt = float(cozum.get("dusulecek_metre") or 0.0)
            raf_no = str(cozum.get("raf_no", "")).strip()
            aciklama = str(cozum.get("aciklama", "")).strip()
            _, markup, mesaj_metni = _top_guncelleme_onay_hazirla(
                aksiyon,
                top_idleri,
                dusulecek_mt=dusulecek_mt,
                raf_no=raf_no,
                aciklama=aciklama,
            )
            _sohbet_gecmisi_ekle(uid, "Asistan", mesaj_metni)
            _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + mesaj_metni, reply_markup=markup, motor=motor)
            return

        if aksiyon == "fis_pdf_gonder":
            fis_no = str(cozum.get("fis_no", "")).strip()
            dosya_adi, pdf_bytes, bilgi = _gecmis_fis_pdf_getir(fis_no)
            _sohbet_gecmisi_ekle(uid, "Asistan", bilgi)
            if pdf_bytes:
                imza = f"\n\n_⚡ {motor}_" if motor == "DeepSeek" else (f"\n\n_✨ {motor}_" if motor == "Gemini" else "")
                bot.edit_message_text(baslik_prefix + bilgi + imza, chat_id=message.chat.id, message_id=bekle_msg.message_id)
                bot.send_document(message.chat.id, document=(dosya_adi, pdf_bytes))
            else:
                _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + bilgi, motor=motor)
            return

        yanit = str(cozum.get("yanit_metni", "")).strip() or "Tam olarak ne yapmak istediğini biraz daha açar mısın?"
        _sohbet_gecmisi_ekle(uid, "Asistan", yanit)
        _uzun_mesaj_gonder(bot, message.chat.id, bekle_msg.message_id, baslik_prefix + yanit, motor=motor)

    @bot.message_handler(content_types=["document"])
    def handle_document(message):
        if not yetkili_mi(message):
            return
        doc = message.document
        dosya_adi = str(getattr(doc, "file_name", "") or "").strip()
        if not (dosya_adi.lower().endswith(".xlsx") or dosya_adi.lower().endswith(".csv")):
            bot.reply_to(message, "⚠️ Toplu sayım aktarımı için `.xlsx` veya `.csv` dosyası gönderin.")
            return

        bekle = bot.reply_to(message, f"📥 `{dosya_adi}` okunuyor...")
        try:
            dosya_bilgi = bot.get_file(doc.file_id)
            dosya_bytes = bot.download_file(dosya_bilgi.file_path)
            _, markup, mesaj_metni = _excel_csv_toplu_sayim_hazirla(dosya_bytes, dosya_adi)
            bot.edit_message_text(mesaj_metni, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)
        except Exception as e:
            bot.edit_message_text(f"❌ Dosya okuma hatası: `{e}`", chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.message_handler(content_types=["voice", "audio"])
    def handle_voice(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "⏳ İşleniyor...")
        try:
            ses_obj = message.voice if message.voice else message.audio
            dosya_bilgi = bot.get_file(ses_obj.file_id)
            ses_bytes = bot.download_file(dosya_bilgi.file_path)
            mime = getattr(ses_obj, "mime_type", None) or "audio/ogg"

            cozum, hata = _dogaclama_komut_coz(message.from_user.id, ses_bytes=ses_bytes, mime_tipi=mime)
            if hata or not cozum:
                bot.edit_message_text(hata or "⚠️ Ses kaydı çözümlenemedi.", chat_id=message.chat.id, message_id=bekle.message_id)
                return

            uid = message.from_user.id
            with _ISLEM_KILIDI:
                aktif_sayim = uid in _AKTIF_SAYIM_OTURUMLARI

            transkript = str(cozum.get("transkript", "")).strip()
            if aktif_sayim and transkript:
                norm_t = _metin_normalize_tr(transkript)
                kullanici_adi = f"Telegram ({message.from_user.first_name or 'Emir'})"
                if norm_t in ("sayim kapat", "sayimi kapat", "bitir", "tamamla"):
                    with _ISLEM_KILIDI:
                        ot = _AKTIF_SAYIM_OTURUMLARI.pop(uid, None)
                    oz = f"🔴 *Sayım Oturumu Kapatıldı*\nToplam Girilen: *{ot['toplam_top']} Top* • *{ot['toplam_mt']:,.2f} mt*\n\n_✨ Gemini_"
                    bot.edit_message_text(f"🗣️ _\"{transkript}\"_\n\n{oz}", chat_id=message.chat.id, message_id=bekle.message_id)
                    return
                if norm_t in ("geri al", "son partiyi sil", "iptal et", "son islemi geri al"):
                    sonuc = _sayim_son_parti_geri_al(uid) or _yedekten_geri_yukle(user_id=uid)
                    bot.edit_message_text(f"🗣️ _\"{transkript}\"_\n\n{sonuc}\n\n_✨ Gemini_", chat_id=message.chat.id, message_id=bekle.message_id)
                    return
                metreler = _metre_listesi_cikar(transkript)
                if metreler:
                    sonuc, markup = _sayim_partisi_kaydet(uid, metreler, kullanici_adi=kullanici_adi)
                    bot.edit_message_text(
                        f"🗣️ _\"{transkript}\"_\n\n{sonuc}\n\n_✨ Gemini_",
                        chat_id=message.chat.id,
                        message_id=bekle.message_id,
                        reply_markup=markup,
                    )
                    return

            _dogaclama_yanit_isle(message, bekle, cozum, sesli_mi=True)
        except Exception as e:
            bot.edit_message_text(f"❌ Hata: `{e}`", chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.message_handler(content_types=["photo"])
    def handle_photo(message):
        if not yetkili_mi(message):
            return
        bekle = bot.reply_to(message, "🔍 Fiş / Sayım kağıdı okunuyor...")
        try:
            en_buyuk_foto = message.photo[-1]
            dosya_bilgi = bot.get_file(en_buyuk_foto.file_id)
            foto_bytes = bot.download_file(dosya_bilgi.file_path)

            okunan = fisi_yapay_zeka_ile_oku(foto_bytes)
            toplar = _sahte_barkod_temizle(okunan.get("toplar", []))
            gecerli_toplar = [t for t in toplar if sayi_temizle(t.get("metre", 0)) > 0]

            if not gecerli_toplar:
                bot.edit_message_text(
                    "⚠️ Görsel üzerinde okunabilir top/metre satırı bulunamadı.",
                    chat_id=message.chat.id,
                    message_id=bekle.message_id,
                )
                return

            boyahane = str(okunan.get("boyahane", "Fason Boyahane")).strip() or "Fason Boyahane"
            kumas = str(okunan.get("kumas_cinsi", "")).strip()
            b_kod = str(okunan.get("boyahane_renk_kodu", "")).strip()

            with ThreadPoolExecutor(max_workers=2) as ex:
                f_esl = ex.submit(_ws_to_df_bot, ws_eslestirme, ESLESTIRME_KOLONLARI, "eslestirme")
                f_krt = ex.submit(_ws_to_df_bot, ws_kartela, KARTELA_KOLONLARI, "kartela")
                df_esl = f_esl.result()
                df_krt = f_krt.result()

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
                "ekleyen": f"Telegram ({message.from_user.first_name or 'Emir'})",
                "kartela_var": kartela_var,
                "esl_var": esl_zaten_var,
                "akilli_oneri": akilli_oneri,
            }
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER[islem_id] = islem_veri

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem_veri)
            bot.edit_message_text(ozet, chat_id=message.chat.id, message_id=bekle.message_id, reply_markup=markup)
        except Exception as e:
            bot.edit_message_text(f"❌ Görsel okuma hatası: `{e}`", chat_id=message.chat.id, message_id=bekle.message_id)

    @bot.callback_query_handler(func=lambda call: True)
    def handle_callback(call):
        if call.from_user.id not in yetkili_idler:
            bot.answer_callback_query(call.id, "Yetkisiz işlem.")
            return

        data = call.data or ""
        uid = call.from_user.id
        kullanici_etiket = f"Telegram ({call.from_user.first_name or 'Emir'})"

        if data.startswith("gerial_"):
            yedek_id = data.replace("gerial_", "", 1)
            bot.answer_callback_query(call.id, "Geri alınıyor...")
            sonuc = _yedekten_geri_yukle(yedek_id=yedek_id, user_id=uid)
            bot.edit_message_text(sonuc, chat_id=call.message.chat.id, message_id=call.message.message_id)
            return

        if data.startswith("iptal_"):
            islem_id = data.replace("iptal_", "", 1)
            with _ISLEM_KILIDI:
                _BEKLEYEN_ISLEMLER.pop(islem_id, None)
                _KULLANICI_ADIM_BEKLEYEN.pop(uid, None)
            bot.edit_message_text("❌ İşlem iptal edildi (veritabanına yazılmadı).", chat_id=call.message.chat.id, message_id=call.message.message_id)
            bot.answer_callback_query(call.id, "İptal edildi.")
            return

        if data.startswith("eklerenk_"):
            parcalar = data.split("_", 2)
            if len(parcalar) < 3:
                return
            secim_id, secilen_r_no = parcalar[1], parcalar[2]
            with _ISLEM_KILIDI:
                secim_veri = _BEKLEYEN_ISLEMLER.pop(secim_id, None)
            if not secim_veri:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return
            _, markup, mesaj_metni = _manuel_stok_ekle_hazirla(
                renk_no=secilen_r_no,
                renk_veya_kalite=secilen_r_no,
                metreler=secim_veri["metreler"],
                hedef_durum=secim_veri["hedef_durum"],
                raf_no=secim_veri["raf_no"],
                tedarikci=secim_veri["tedarikci"],
                aciklama=secim_veri["aciklama"],
            )
            bot.edit_message_text(mesaj_metni, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
            bot.answer_callback_query(call.id)
            return

        if data.startswith("hatmus_"):
            parcalar = data.split("_", 2)
            if len(parcalar) < 3:
                return
            secim_id, idx_str = parcalar[1], parcalar[2]
            with _ISLEM_KILIDI:
                secim_veri = _BEKLEYEN_ISLEMLER.pop(secim_id, None)
            if not secim_veri:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return
            adaylar = secim_veri.get("adaylar", [])
            idx = int(idx_str) if idx_str.isdigit() else 0
            secilen_firma = adaylar[idx] if idx < len(adaylar) else ""
            _, markup, mesaj_metni = _hatali_satis_hazirla(
                firma_aranan=secilen_firma,
                top_idleri=secim_veri["top_idleri"],
                satilacak_mt=secim_veri["satilacak_metre"],
                ambar_adi=secim_veri["ambar"],
                zorunlu_firma_adi=secilen_firma,
            )
            bot.edit_message_text(mesaj_metni, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
            bot.answer_callback_query(call.id)
            return

        if data.startswith("svkmus_"):
            parcalar = data.split("_", 2)
            if len(parcalar) < 3:
                return
            secim_id, idx_str = parcalar[1], parcalar[2]
            with _ISLEM_KILIDI:
                secim_veri = _BEKLEYEN_ISLEMLER.pop(secim_id, None)
            if not secim_veri:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return
            adaylar = secim_veri.get("adaylar", [])
            idx = int(idx_str) if idx_str.isdigit() else 0
            secilen_firma = adaylar[idx] if idx < len(adaylar) else ""
            _, markup, mesaj_metni = _sevkiyat_hazirla_akilli(
                secilen_firma,
                secim_veri["renk_veya_kalite"],
                secim_veri["adet"],
                secim_veri["ambar"],
                zorunlu_renk_no=secim_veri.get("zorunlu_renk_no"),
                zorunlu_firma_adi=secilen_firma,
                zorunlu_top_idleri=secim_veri.get("zorunlu_top_idleri"),
            )
            bot.edit_message_text(mesaj_metni, chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=markup)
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
                zorunlu_firma_adi=secim_veri["firma"],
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

            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
            if df_krt.empty:
                bot.answer_callback_query(call.id, "Kayıtlı kartela yok.")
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
                f"🎨 *{islem['boyahane']} (`{islem.get('b_kod') or '-'}`)* için kartela rengi seçin:",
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

            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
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
                    _KULLANICI_ADIM_BEKLEYEN[uid] = {
                        "islem_id": islem_id,
                        "chat_id": call.message.chat.id,
                        "message_id": call.message.message_id,
                    }
            if not islem:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return

            ornek_kumas = _tr_buyuk(islem.get("kumas") or "SÜPER TAFTA")
            bot.send_message(
                call.message.chat.id,
                f"➕ *Yeni Kartela Rengi Ekle* _(Otomatik BÜYÜK HARF kaydedilir)_\n"
                f"Format: `Renk No | Kalite Adı | Renk Adı` (Örn: `5321 | {ornek_kumas} | SİYAH`)",
            )
            bot.answer_callback_query(call.id)
            return

        if data.startswith("onay_"):
            islem_id = data.replace("onay_", "", 1)
            with _ISLEM_KILIDI:
                islem = _BEKLEYEN_ISLEMLER.pop(islem_id, None)

            if not islem:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş veya tamamlanmış.")
                return

            bot.answer_callback_query(call.id, "Kaydediliyor...")

            if islem["tip"] == "fis_al":
                try:
                    if not islem.get("renk_no"):
                        bot.edit_message_text("⚠️ Renk No seçilmeden kayıt yapılamaz.", chat_id=call.message.chat.id, message_id=call.message.message_id)
                        return

                    r_no_buyuk = _tr_buyuk(islem["renk_no"])
                    k_ad_buyuk = _tr_buyuk(islem.get("kartela_kalite") or islem.get("kumas", ""))
                    r_ad_buyuk = _tr_buyuk(islem.get("kartela_renk_adi", ""))

                    toplar_baslik_kontrol()
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)

                    yedek_id = _yedek_al(
                        uid,
                        f"Fiş Girişi ({r_no_buyuk}: {len(islem['toplar'])} Top)",
                        ["toplar", "kartela", "eslestirme"],
                    )

                    if not islem["kartela_var"]:
                        ws_kartela.append_row(
                            [metin_hucre_temizle(r_no_buyuk), metin_hucre_temizle(k_ad_buyuk), metin_hucre_temizle(r_ad_buyuk), ""],
                            value_input_option="USER_ENTERED",
                        )
                    if not islem["esl_var"] and islem.get("b_kod"):
                        ws_eslestirme.append_row(
                            [islem["boyahane"], islem["b_kod"], r_no_buyuk],
                            value_input_option="USER_ENTERED",
                        )

                    mevcut_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
                    son_id = int(pd.to_numeric(mevcut_toplar["id"], errors="coerce").max()) if not mevcut_toplar.empty else 0
                    zaman = _tr_damga()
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
                                son_id, r_no_buyuk, islem["boyahane"], islem["b_kod"],
                                tr_sayi_yaz(mt_v), tr_sayi_yaz(kg_v), "Depoda", brk_v,
                                islem["ekleyen"], zaman, "", "",
                            ])

                    ws_toplar.append_rows(yeni_satirlar, value_input_option="USER_ENTERED")
                    _cache_temizle()
                    bot.edit_message_text(
                        f"✅ *Stoğa Kaydedildi*\n"
                        f"• *Kartela:* `{r_no_buyuk}` — {k_ad_buyuk} {r_ad_buyuk}\n"
                        f"• *Eklenen:* *{len(yeni_satirlar)} Top* • *{toplam_mt:.2f} mt*",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Kayıt hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "manuel_stok_ekle":
                try:
                    toplar_baslik_kontrol()
                    yedek_id = _yedek_al(
                        uid,
                        f"Manuel Top Girişi ({islem['renk_no']}: {len(islem['metreler'])} Top)",
                        ["toplar"],
                    )
                    mevcut_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
                    son_id = int(pd.to_numeric(mevcut_toplar["id"], errors="coerce").max()) if not mevcut_toplar.empty else 0
                    zaman = _tr_damga()
                    tarih_kisa = _tr_simdi().strftime("%d.%m.%Y")
                    yeni_satirlar = []
                    bas_id = son_id + 1

                    for mt_v in islem["metreler"]:
                        son_id += 1
                        yeni_satirlar.append([
                            son_id,
                            islem["renk_no"],
                            islem["tedarikci"],
                            "-",
                            tr_sayi_yaz(mt_v),
                            tr_sayi_yaz(0.0),
                            islem["durum"],
                            "",
                            kullanici_etiket,
                            zaman,
                            metin_hucre_temizle(islem["raf_no"]),
                            f"[{tarih_kisa} {islem['aciklama'] or 'Telegram Giriş'}]",
                        ])

                    ws_toplar.append_rows(yeni_satirlar, value_input_option="USER_ENTERED")
                    _cache_temizle("toplar")
                    toplam_mt = sum(islem["metreler"])
                    bot.edit_message_text(
                        f"✅ *Toplar Stoğa Eklendi*\n"
                        f"• *Kartela:* `{islem['renk_no']}` — {islem['kalite_ad']} {islem['renk_adi']}\n"
                        f"• *Eklenen:* *{len(yeni_satirlar)} Top* (`#{bas_id}..#{son_id}`) • *{toplam_mt:,.2f} mt*",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Stok ekleme hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "excel_toplu_sayim":
                try:
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    toplar_baslik_kontrol()
                    yedek_id = _yedek_al(
                        uid,
                        f"Excel/CSV Sayım ({islem['dosya_adi']}: {len(islem['satirlar'])} Top)",
                        ["toplar", "kartela"],
                    )
                    mevcut_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
                    son_id = int(pd.to_numeric(mevcut_toplar["id"], errors="coerce").max()) if not mevcut_toplar.empty else 0
                    zaman = _tr_damga()
                    tarih_kisa = _tr_simdi().strftime("%d.%m.%Y")

                    yeni_toplar = []
                    for s in islem["satirlar"]:
                        son_id += 1
                        yeni_toplar.append([
                            son_id,
                            s["renk_no"],
                            "Toplu Sayım",
                            "-",
                            tr_sayi_yaz(s["metre"]),
                            tr_sayi_yaz(s["kg"]),
                            s["durum"],
                            "",
                            kullanici_etiket,
                            zaman,
                            metin_hucre_temizle(s["raf_no"]),
                            f"[{tarih_kisa} Excel/CSV Sayım]",
                        ])

                    if islem["yeni_kartelalar"]:
                        ws_kartela.append_rows(islem["yeni_kartelalar"], value_input_option="USER_ENTERED")
                    ws_toplar.append_rows(yeni_toplar, value_input_option="USER_ENTERED")
                    _cache_temizle()
                    bot.edit_message_text(
                        f"✅ *Toplu Sayım Dosyası Aktarıldı*\n"
                        f"• *Eklenen Top:* *{len(yeni_toplar)} Top* • *{islem['toplam_mt']:,.2f} mt*\n"
                        f"• *Yeni Açılan Kartela:* *{len(islem['yeni_kartelalar'])} Adet*",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Aktarım hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "iade_stok_ekle":
                try:
                    toplar_baslik_kontrol()
                    sevkiyat_baslik_kontrol()
                    yedek_id = _yedek_al(
                        uid,
                        f"Müşteri İade Girişi ({islem['renk_no']}: {len(islem['metreler'])} Top)",
                        ["toplar", "sevkiyat"],
                    )
                    mevcut_toplar = _ws_to_df_bot(ws_toplar, TOPLAR_KOLONLARI, cache_key="toplar", taze=True)
                    son_id = int(pd.to_numeric(mevcut_toplar["id"], errors="coerce").max()) if not mevcut_toplar.empty else 0

                    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat", taze=True)
                    son_svk_id = int(pd.to_numeric(df_svk["id"], errors="coerce").max()) if not df_svk.empty else 0

                    simdi_tr = _tr_simdi()
                    zaman = simdi_tr.strftime("%d.%m.%Y %H:%M")
                    tarih_kisa = simdi_tr.strftime("%d.%m.%Y")
                    gercek_firma = islem["firma"]
                    iade_fis_no = f"IADE-{simdi_tr.strftime('%Y%m%d')}-{son_svk_id + 1}"
                    not_metni = f"[{tarih_kisa} İade Dönüşü ({gercek_firma or 'Müşteri'}) - Fiş:{iade_fis_no}]"

                    yeni_top_satirlar = []
                    iade_svk_satirlar = []
                    eklenen_idler = []

                    for mt_v in islem["metreler"]:
                        son_id += 1
                        eklenen_idler.append(f"#{son_id} ({mt_v:.2f}m)")
                        yeni_top_satirlar.append([
                            son_id,
                            islem["renk_no"],
                            f"İade ({gercek_firma})" if gercek_firma else "Müşteri İadesi",
                            "-",
                            tr_sayi_yaz(mt_v),
                            tr_sayi_yaz(0.0),
                            islem["durum"],
                            "",
                            kullanici_etiket,
                            zaman,
                            metin_hucre_temizle(islem["raf_no"]),
                            not_metni,
                        ])

                        if gercek_firma:
                            son_svk_id += 1
                            iade_svk_satirlar.append([
                                son_svk_id,
                                iade_fis_no,
                                tarih_kisa,
                                gercek_firma,
                                islem["renk_no"],
                                tr_sayi_yaz(-mt_v),
                                tr_sayi_yaz(0.0),
                                son_id,
                                kullanici_etiket,
                                zaman,
                            ])

                    ws_toplar.append_rows(yeni_top_satirlar, value_input_option="USER_ENTERED")
                    if iade_svk_satirlar:
                        ws_sevkiyat.append_rows(iade_svk_satirlar, value_input_option="USER_ENTERED")
                    _cache_temizle()

                    toplam_mt = sum(islem["metreler"])
                    cari_satiri = f"\n• *Cari Mutabakat:* `{iade_fis_no}` (-{toplam_mt:.2f} mt mahsup işlendi)" if iade_svk_satirlar else ""
                    bot.edit_message_text(
                        f"✅ *İade Toplar Stoğa Alındı*\n"
                        f"• *Müşteri:* {gercek_firma or '-'}\n"
                        f"• *Kartela:* `{islem['renk_no']}` — *{islem['kalite_ad']} {islem['renk_adi']}*\n"
                        f"• *Eklenen:* *{len(islem['metreler'])} Top* • *{toplam_mt:.2f} mt*\n"
                        f"• *Yeni Toplar:* {', '.join(eklenen_idler)}{cari_satiri}",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ İade kayıt hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "top_guncelleme":
                try:
                    yedek_id = _yedek_al(
                        uid,
                        f"Top Güncelleme ({islem['alt_aksiyon']}: {', '.join(islem['top_idleri'])})",
                        ["toplar"],
                    )
                    sonuc_metni = _top_guncelleme_islem_yap(
                        islem["alt_aksiyon"],
                        islem["top_idleri"],
                        dusulecek_mt=islem["dusulecek_mt"],
                        raf_no=islem["raf_no"],
                        aciklama=islem["aciklama"],
                        kullanici_adi=kullanici_etiket,
                    )
                    bot.edit_message_text(
                        sonuc_metni,
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Güncelleme hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "musteri_ekle":
                try:
                    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
                    yedek_id = _yedek_al(uid, f"Yeni Cari Ekleme ({islem['firma']})", ["musteriler"])
                    ws_musteriler.append_row(
                        [
                            metin_hucre_temizle(islem["firma"]),
                            metin_hucre_temizle(islem["telefon"]),
                            metin_hucre_temizle(islem["eposta"]),
                            metin_hucre_temizle(islem["adres"]),
                        ],
                        value_input_option="USER_ENTERED",
                    )
                    _cache_temizle("musteriler")
                    bot.edit_message_text(
                        f"✅ *Yeni Cari Eklendi:* *{islem['firma']}*",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Cari ekleme hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "kartela_ekle":
                try:
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    yedek_id = _yedek_al(uid, f"Yeni Kartela ({islem['renk_no']})", ["kartela"])
                    ws_kartela.append_row(
                        [
                            metin_hucre_temizle(islem["renk_no"]),
                            metin_hucre_temizle(islem["kalite_ad"]),
                            metin_hucre_temizle(islem["renk_adi"]),
                            "",
                        ],
                        value_input_option="USER_ENTERED",
                    )
                    _cache_temizle("kartela")
                    bot.edit_message_text(
                        f"✅ *Kartela Rengi Eklendi:* `{islem['renk_no']}` — *{islem['kalite_ad']} {islem['renk_adi']}*".strip(),
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Kartela ekleme hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "sevkiyat_iptal":
                try:
                    yedek_id = _yedek_al(uid, f"Fiş İptali ({islem['fis_no']})", ["toplar", "sevkiyat"])
                    sonuc = _sevkiyat_iptal_bot(islem["fis_no"])
                    bot.edit_message_text(
                        sonuc,
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Fiş iptal hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "hatali_satis":
                try:
                    toplar_baslik_kontrol()
                    sevkiyat_baslik_kontrol()
                    yedek_id = _yedek_al(
                        uid,
                        f"Hatalı Satış ({islem['firma']} - {islem['fis_no']})",
                        ["toplar", "sevkiyat"],
                    )
                    tum_satirlar = ws_toplar.get_all_values()
                    baslik = tum_satirlar[0]
                    for k in TOPLAR_KOLONLARI:
                        if k not in baslik:
                            baslik.append(k)

                    idx_id = baslik.index("id")
                    idx_mt = baslik.index("metre")
                    idx_kg = baslik.index("kg")
                    idx_durum = baslik.index("durum")
                    idx_not = baslik.index("konum_notu")

                    kalem_map = {str(k["id"]).strip(): k for k in islem["kalemler"]}
                    simdi_tr = _tr_simdi()
                    tarih = simdi_tr.strftime("%d.%m.%Y")
                    zaman = simdi_tr.strftime("%d.%m.%Y %H:%M")

                    guncel_satirlar = [baslik]
                    for r in tum_satirlar[1:]:
                        r_tam = r + [""] * (len(baslik) - len(r))
                        tid = str(r_tam[idx_id]).strip()
                        if tid in kalem_map:
                            k_bilgi = kalem_map[tid]
                            eski_not = str(r_tam[idx_not]).strip()
                            if k_bilgi["tamami_mi"]:
                                r_tam[idx_durum] = "Sevk Edildi"
                                not_ek = f"[{tarih} Hatalı Havuzdan Sevk Edildi ({islem['firma']} - {islem['fis_no']}) - {kullanici_etiket}]"
                            else:
                                r_tam[idx_mt] = tr_sayi_yaz(k_bilgi["kalan_mt"])
                                r_tam[idx_kg] = tr_sayi_yaz(k_bilgi["kalan_kg"])
                                r_tam[idx_durum] = "Hatalı"
                                not_ek = f"[{tarih} Hatalı Kesim Satışı (-{k_bilgi['sevk_mt']:.2f} mt -> {islem['firma']}, Fiş:{islem['fis_no']}) - {kullanici_etiket}]"
                            r_tam[idx_not] = f"{eski_not} | {not_ek}".strip(" |")
                        guncel_satirlar.append(r_tam[:len(baslik)])

                    ws_toplar.clear()
                    ws_toplar.update("A1", guncel_satirlar, value_input_option="USER_ENTERED")

                    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat", taze=True)
                    son_svk_id = int(pd.to_numeric(df_svk["id"], errors="coerce").max()) if not df_svk.empty else 0

                    svk_rows = []
                    pdf_satirlari = []
                    for k in islem["kalemler"]:
                        son_svk_id += 1
                        tid_str = str(k["id"]).strip()
                        svk_rows.append([
                            son_svk_id,
                            islem["fis_no"],
                            tarih,
                            islem["firma"],
                            k["renk_no"],
                            tr_sayi_yaz(k["sevk_mt"]),
                            tr_sayi_yaz(k["sevk_kg"]),
                            int(tid_str) if tid_str.isdigit() else tid_str,
                            kullanici_etiket,
                            zaman,
                        ])
                        pdf_satirlari.append({
                            "Barkod": k["barkod"],
                            "Kalite Adı": f"{k['kalite_ad']} (2. Kalite)",
                            "Renk No": k["renk_no"],
                            "Renk Adı": k["renk_adi"],
                            "Metre (mt)": k["sevk_mt"],
                            "Kilo (kg)": k["sevk_kg"],
                        })

                    ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")
                    _cache_temizle()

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
                        f"✅ *Hatalı Havuz Satışı Tamamlandı*\n"
                        f"• *Müşteri:* {islem['firma']}\n"
                        f"• *Fiş No:* `{islem['fis_no']}`\n"
                        f"• *Satılan:* *{len(ceki_df)} Parça/Top* • *{toplam_mt:.2f} mt*\n"
                        f"• *E-Posta:* {mail_not}",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                    bot.send_document(
                        chat_id=call.message.chat.id,
                        document=(dosya_adi, pdf_bytes),
                        caption=f"📄 {islem['firma']} — Çeki Listesi (`{islem['fis_no']}`)",
                    )
                except Exception as e:
                    bot.edit_message_text(f"❌ Hatalı satış hatası: `{e}`", chat_id=call.message.chat.id, message_id=call.message.message_id)

            elif islem["tip"] == "sevkiyat":
                try:
                    sevkiyat_baslik_kontrol()
                    yedek_id = _yedek_al(
                        uid,
                        f"Sevkiyat ({islem['firma']} - {islem['fis_no']})",
                        ["toplar", "sevkiyat"],
                    )
                    df_svk = _ws_to_df_bot(ws_sevkiyat, SEVKIYAT_KOLONLARI, cache_key="sevkiyat", taze=True)
                    son_svk_id = int(pd.to_numeric(df_svk["id"], errors="coerce").max()) if not df_svk.empty else 0
                    tum_idler = ws_toplar.col_values(1)

                    simdi_tr = _tr_simdi()
                    tarih = simdi_tr.strftime("%d.%m.%Y")
                    zaman = simdi_tr.strftime("%d.%m.%Y %H:%M")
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
                            kullanici_etiket, zaman,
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
                    _cache_temizle()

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
                        f"✅ *Sevkiyat Tamamlandı*\n"
                        f"• *Müşteri:* {islem['firma']}\n"
                        f"• *Fiş No:* `{islem['fis_no']}`\n"
                        f"• *Miktar:* *{len(ceki_df)} Top* • *{toplam_mt:.2f} mt*\n"
                        f"• *E-Posta:* {mail_not}",
                        chat_id=call.message.chat.id,
                        message_id=call.message.message_id,
                        reply_markup=_geri_al_butonu_ekle(yedek_id),
                    )
                    bot.send_document(
                        chat_id=call.message.chat.id,
                        document=(dosya_adi, pdf_bytes),
                        caption=f"📄 {islem['firma']} — Çeki Listesi (`{islem['fis_no']}`)",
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

        uid = message.from_user.id
        norm_metin = _metin_normalize_tr(metin)
        kullanici_adi = f"Telegram ({message.from_user.first_name or 'Emir'})"

        if norm_metin in ("yenile", "tazele", "verileri yenile", "verileri tazele", "cache temizle"):
            _cache_temizle()
            bot.reply_to(message, "🔄 Veritabanı önbelleği sıfırlandı; canlı veriler çekilecek.")
            return

        if norm_metin in ("geri al", "son islemi geri al", "yanlis oldu geri al"):
            with _ISLEM_KILIDI:
                sayim_var_mi = uid in _AKTIF_SAYIM_OTURUMLARI and bool(_AKTIF_SAYIM_OTURUMLARI[uid].get("son_parti"))
            if sayim_var_mi:
                bot.reply_to(message, _sayim_son_parti_geri_al(uid))
            else:
                bot.reply_to(message, _yedekten_geri_yukle(user_id=uid))
            return

        if norm_metin.startswith("sayim ac") or norm_metin.startswith("sayim baslat"):
            icerik = re.sub(r"^(sayım\s*aç|sayim\s*ac|sayım\s*başlat|sayim\s*baslat)\s*:?\s*", "", metin, flags=re.IGNORECASE).strip()
            if "|" in icerik:
                parcalar = [p.strip() for p in icerik.split("|")]
                sonuc = _sayim_oturumu_baslat(
                    user_id=uid,
                    renk_no=parcalar[0] if len(parcalar) > 0 else "",
                    kalite_ad=parcalar[1] if len(parcalar) > 1 else "",
                    renk_adi=parcalar[2] if len(parcalar) > 2 else "",
                    raf_no=parcalar[3] if len(parcalar) > 3 else "",
                )
                bot.reply_to(message, sonuc)
                return

        with _ISLEM_KILIDI:
            aktif_sayim = _AKTIF_SAYIM_OTURUMLARI.get(uid)

        if aktif_sayim:
            if norm_metin in ("sayim kapat", "sayimi kapat", "sayim bitir", "bitir", "tamamla"):
                with _ISLEM_KILIDI:
                    ot = _AKTIF_SAYIM_OTURUMLARI.pop(uid, None)
                bot.reply_to(
                    message,
                    f"🔴 *Seri Sayım Oturumu Kapatıldı*\n"
                    f"• *Son Kartela:* `{ot['renk_no']}` — {ot['kalite_ad']} {ot['renk_adi']}\n"
                    f"• *Oturum Toplamı:* *{ot['toplam_top']} Top* • *{ot['toplam_mt']:,.2f} mt*",
                )
                return

            if norm_metin in ("son partiyi sil", "son partiyi geri al"):
                bot.reply_to(message, _sayim_son_parti_geri_al(uid) or "⚠️ Geri alınacak bir son parti bulunmuyor.")
                return

            if norm_metin.startswith("raf "):
                yeni_raf = _tr_buyuk(metin.split(" ", 1)[1])
                with _ISLEM_KILIDI:
                    aktif_sayim["raf_no"] = yeni_raf
                bot.reply_to(message, f"📍 Aktif Raf güncellendi: *{yeni_raf}*")
                return

            if norm_metin.startswith("renk "):
                yeni_renk_sorgu = metin.split(" ", 1)[1].strip()
                sonuc = _sayim_oturumu_baslat(
                    user_id=uid,
                    renk_veya_kalite=yeni_renk_sorgu,
                    raf_no=aktif_sayim.get("raf_no", ""),
                    durum=aktif_sayim.get("durum", "Depoda"),
                )
                bot.reply_to(message, sonuc)
                return

            metreler = _metre_listesi_cikar(metin)
            if metreler:
                sonuc, markup = _sayim_partisi_kaydet(uid, metreler, kullanici_adi=kullanici_adi)
                bot.reply_to(message, sonuc, reply_markup=markup)
                return

        with _ISLEM_KILIDI:
            bekleyen_adim = _KULLANICI_ADIM_BEKLEYEN.get(uid)

        if bekleyen_adim:
            parcalar = [p.strip() for p in metin.split("|")]
            if len(parcalar) < 2 or not parcalar[0] or not parcalar[1]:
                bot.reply_to(
                    message,
                    "⚠️ Format: `Renk No | Kalite Adı | Renk Adı`\nÖrn: `5321 | SÜPER TAFTA | SİYAH`",
                )
                return

            yeni_r_no = _tr_buyuk(parcalar[0])
            yeni_k_ad = _tr_buyuk(parcalar[1])
            yeni_r_ad = _tr_buyuk(parcalar[2]) if len(parcalar) >= 3 else ""

            with _ISLEM_KILIDI:
                _KULLANICI_ADIM_BEKLEYEN.pop(uid, None)
                islem_id = bekleyen_adim["islem_id"]
                islem = _BEKLEYEN_ISLEMLER.get(islem_id)

            if not islem:
                bot.reply_to(message, "⚠️ İşlem süresi dolmuş, fotoğrafı tekrar gönderin.")
                return

            df_krt = _ws_to_df_bot(ws_kartela, KARTELA_KOLONLARI, cache_key="kartela")
            zaten_var = (not df_krt.empty and yeni_r_no in df_krt["renk_no"].astype(str).str.strip().apply(_tr_buyuk).values)

            islem["renk_no"] = yeni_r_no
            islem["kartela_kalite"] = yeni_k_ad
            islem["kartela_renk_adi"] = yeni_r_ad
            islem["kartela_var"] = zaten_var
            islem["esl_var"] = False
            islem["akilli_oneri"] = False

            ozet, markup = _fis_onay_mesaji_ve_butonlari_hazirla(islem_id, islem)
            bot.send_message(message.chat.id, ozet, reply_markup=markup)
            return

        bekle = bot.reply_to(message, "⏳ İşleniyor...")
        try:
            cozum, hata = _dogaclama_komut_coz(uid, metin_komut=metin)
            if hata or not cozum:
                yanit, markup = _stok_ozeti_hesapla(metin)
                _uzun_mesaj_gonder(bot, message.chat.id, bekle.message_id, yanit, reply_markup=markup)
                return
            _dogaclama_yanit_isle(message, bekle, cozum, sesli_mi=False)
        except Exception as e:
            bot.edit_message_text(f"❌ İşlem hatası: `{e}`", chat_id=message.chat.id, message_id=bekle.message_id)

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
