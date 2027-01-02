import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
import streamlit as st
import telebot
from google import genai
from google.genai import types as gtypes
from telebot import types

from ai_ocr import fisi_yapay_zeka_ile_oku
from config_db import (
    ESLESTIRME_KOLONLARI,
    KARTELA_KOLONLARI,
    MUSTERI_KOLONLARI,
    SEVKIYAT_KOLONLARI,
    TOPLAR_KOLONLARI,
    _secrets_den_deger_bul,
    kolonlari_tamamla,
    sevkiyat_baslik_kontrol,
    toplar_baslik_kontrol,
    ws_eslestirme,
    ws_kartela,
    ws_musteriler,
    ws_sevkiyat,
    ws_toplar,
)
from email_service import ceki_listesi_otomatik_mail_gonder
from pdf_service import pdf_olustur, stok_katalog_gorseli_olustur
from utils import (
    barkod_temizle,
    metin_hucre_temizle,
    sayi_temizle,
    sonraki_fis_no_getir,
    tr_kucuk,
    tr_sayi_yaz,
)

TR_SAAT = ZoneInfo("Europe/Istanbul")
_CACHE_TTL_SN = 300.0

_KILIT = threading.Lock()
_BEKLEYEN = {}
_YEDEKLER = {}
_SON_YEDEK_USER = {}
_ADIM_BEKLEYEN = {}
_SAYIM_OTURUM = {}
_SOHBET = {}
_CACHE = {}
_HAFIZA_WS = None

_WS_HARITA = {
    "toplar": ws_toplar,
    "sevkiyat": ws_sevkiyat,
    "kartela": ws_kartela,
    "eslestirme": ws_eslestirme,
    "musteriler": ws_musteriler,
}


# ---------------------------------------------------------------------------
# 1. TEMEL YARDIMCILAR & ÖNBELLEK
# ---------------------------------------------------------------------------
def _simdi():
    return datetime.now(TR_SAAT)


def _damga():
    return _simdi().strftime("%d.%m.%Y %H:%M")


def _buyuk(metin):
    s = str(metin or "").strip()
    return s.replace("i", "İ").replace("ı", "I").upper() if s else ""


def _norm(metin):
    tr_map = str.maketrans("çğıöşüâîû", "cgiosuaiu")
    s = tr_kucuk(str(metin or "").strip()).translate(tr_map)
    return re.sub(r"[^\w\s]", " ", s).strip()


def _cache_temizle(anahtar=None):
    with _KILIT:
        if anahtar:
            _CACHE.pop(anahtar, None)
        else:
            _CACHE.clear()


def _ws_df(ws, kolonlar, key=None, taze=False):
    now = time.time()
    if key and not taze:
        with _KILIT:
            k = _CACHE.get(key)
            if k and (now - k[0]) < _CACHE_TTL_SN:
                return k[1].copy()

    rows = ws.get_all_values()
    if not rows:
        df = pd.DataFrame(columns=kolonlar)
    else:
        hdr = [str(b).strip() for b in rows[0]]
        data = rows[1:]
        if not data:
            df = pd.DataFrame(columns=hdr)
        else:
            m = len(hdr)
            duz = [(r + [""] * (m - len(r)))[:m] for r in data]
            df = pd.DataFrame(duz, columns=hdr)
        for c in kolonlar:
            if c not in df.columns:
                df[c] = ""

    if key:
        with _KILIT:
            _CACHE[key] = (now, df.copy())
    return df


def _toplar_zengin_df(taze=False):
    """Toplar tablosunu kartela bilgileri ve sayısal kolonlarla birleştirilmiş döndürür."""
    df_t = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=taze)
    df_k = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela", taze=taze)
    if df_t.empty:
        return df_t

    df_t["id_num"] = pd.to_numeric(df_t["id"], errors="coerce").fillna(0).astype(int)
    df_t["renk_no"] = df_t["renk_no"].astype(str).str.strip()
    df_t["metre_num"] = df_t["metre"].apply(sayi_temizle)
    df_t["kg_num"] = df_t["kg"].apply(sayi_temizle)

    if not df_k.empty:
        df_k["renk_no"] = df_k["renk_no"].astype(str).str.strip()
        df_t = df_t.merge(
            df_k[["renk_no", "kalite_ad", "renk_adi"]].drop_duplicates("renk_no"),
            on="renk_no",
            how="left",
        )
    else:
        df_t["kalite_ad"] = ""
        df_t["renk_adi"] = ""

    df_t["kalite_ad"] = df_t["kalite_ad"].fillna("Tanımsız Kalite").astype(str).str.strip()
    df_t["renk_adi"] = df_t["renk_adi"].fillna("").astype(str).str.strip()
    return df_t


def _toplar_satir_guncelle(degisiklik_fn):
    """ws_toplar üzerindeki satırları tek seferde okuyup günceller."""
    toplar_baslik_kontrol()
    tum = ws_toplar.get_all_values()
    if len(tum) <= 1:
        return []

    baslik = tum[0]
    for k in TOPLAR_KOLONLARI:
        if k not in baslik:
            baslik.append(k)
    idx = {k: baslik.index(k) for k in baslik}

    yeni_tablo = [baslik]
    sonuclar = []
    for r in tum[1:]:
        satir = (r + [""] * len(baslik))[: len(baslik)]
        not_bilgi = degisiklik_fn(satir, idx)
        if not_bilgi:
            sonuclar.append(not_bilgi)
        yeni_tablo.append(satir)

    if sonuclar:
        ws_toplar.clear()
        ws_toplar.update("A1", yeni_tablo, value_input_option="USER_ENTERED")
        _cache_temizle("toplar")
    return sonuclar


def _svk_firma_kolonu(df_svk):
    for c in ("firma", "firma_adi", "musteri", "musteri_adi"):
        if c in df_svk.columns:
            return c
    return "firma" if "firma" in df_svk.columns else df_svk.columns[3]


def _metre_listesi_cikar(metin):
    s = re.sub(r"(\d+),(\d+)", r"\1.\2", str(metin or "").strip())
    if not s:
        return []
    out = []
    for p in re.split(r"[\s,;/\n\t]+", s):
        pc = re.sub(r"(mt|m|metre)$", "", p.strip().lower())
        if not pc:
            continue
        if re.fullmatch(r"\d+(\.\d+)?", pc):
            v = float(pc)
            if 0.5 <= v <= 500.0:
                out.append(round(v, 2))
        else:
            return []
    return out


# ---------------------------------------------------------------------------
# 2. YEDEKLEME (GERİ AL), ONAY KARTI & KALICI HAFIZA
# ---------------------------------------------------------------------------
def _yedek_al(uid, aciklama, sayfalar):
    tablolar = {}
    for ad in sayfalar:
        ws = _WS_HARITA.get(ad)
        if ws:
            try:
                tablolar[ad] = ws.get_all_values()
            except Exception:
                pass
    if not tablolar:
        return None

    yid = uuid.uuid4().hex[:10]
    with _KILIT:
        _YEDEKLER[yid] = {"uid": uid, "aciklama": aciklama, "tablolar": tablolar}
        _SON_YEDEK_USER[uid] = yid
        if len(_YEDEKLER) > 30:
            _YEDEKLER.pop(next(iter(_YEDEKLER)), None)
    return yid


def _geri_al_markup(yid):
    if not yid:
        return None
    m = types.InlineKeyboardMarkup()
    m.row(types.InlineKeyboardButton("↩️ Son İşlemi Geri Al", callback_data=f"gerial_{yid}"))
    return m


def _yedekten_geri_yukle(yid=None, uid=None):
    with _KILIT:
        if not yid and uid is not None:
            yid = _SON_YEDEK_USER.get(uid)
        kayit = _YEDEKLER.pop(yid, None) if yid else None
        if kayit and _SON_YEDEK_USER.get(kayit["uid"]) == yid:
            _SON_YEDEK_USER.pop(kayit["uid"], None)

    if not kayit:
        return "⚠️ Geri alınacak aktif bir işlem yedeği bulunamadı."

    try:
        for ad, satirlar in kayit["tablolar"].items():
            ws = _WS_HARITA.get(ad)
            if ws:
                ws.clear()
                if satirlar:
                    ws.update("A1", satirlar, value_input_option="USER_ENTERED")
        _cache_temizle()
        return (
            f"↩️ *İşlem Geri Alındı!*\n"
            f"• *Geri Alınan:* {kayit['aciklama']}\n"
            f"• *Etkilenen Tablolar:* {', '.join(kayit['tablolar'].keys())}"
        )
    except Exception as e:
        return f"❌ Geri alma hatası: `{e}`"


def _onay_karti_olustur(veri, ozet, onay_etiket="✅ Onayla", iptal_etiket="❌ İptal"):
    iid = uuid.uuid4().hex[:10]
    with _KILIT:
        _BEKLEYEN[iid] = veri
    m = types.InlineKeyboardMarkup()
    m.row(
        types.InlineKeyboardButton(onay_etiket, callback_data=f"onay_{iid}"),
        types.InlineKeyboardButton(iptal_etiket, callback_data=f"iptal_{iid}"),
    )
    return iid, m, ozet


def _hafiza_ws():
    global _HAFIZA_WS
    if _HAFIZA_WS is not None:
        return _HAFIZA_WS
    try:
        sh = ws_toplar.spreadsheet
        try:
            _HAFIZA_WS = sh.worksheet("bot_hafiza")
        except Exception:
            _HAFIZA_WS = sh.add_worksheet(title="bot_hafiza", rows=200, cols=4)
            _HAFIZA_WS.append_row(["tarih", "kategori", "kural_notu", "ekleyen"], value_input_option="USER_ENTERED")
        return _HAFIZA_WS
    except Exception:
        return None


def _hafiza_notlari(taze=False):
    ws = _hafiza_ws()
    if not ws:
        return []
    df = _ws_df(ws, ["tarih", "kategori", "kural_notu", "ekleyen"], "bot_hafiza", taze=taze)
    return [
        f"[{str(r.get('kategori') or 'Genel').strip()}] {str(r.get('kural_notu')).strip()}"
        for _, r in df.tail(35).iterrows()
        if str(r.get("kural_notu", "")).strip() and _norm(r.get("kural_notu")) != "kural notu"
    ]


def _hafiza_ekle(not_metni, kategori="İşletme Jargonu", ekleyen="Emir"):
    temiz = str(not_metni or "").strip()
    ws = _hafiza_ws()
    if not temiz or not ws:
        return "⚠️ Not kaydedilemedi."
    if any(_norm(temiz) in _norm(m) for m in _hafiza_notlari(taze=True)):
        return f"ℹ️ Bu kural zaten kayıtlı: _{temiz}_"
    ws.append_row([_damga(), metin_hucre_temizle(kategori or "Genel"), metin_hucre_temizle(temiz), ekleyen], value_input_option="USER_ENTERED")
    _cache_temizle("bot_hafiza")
    return f"🧠 *Hafızaya Kaydedildi:* _{temiz}_"


def _sohbet_ekle(uid, rol, metin):
    s = str(metin or "").strip()
    if not s:
        return
    s = s[:380] + "..." if len(s) > 380 else s
    with _KILIT:
        lst = _SOHBET.setdefault(uid, [])
        lst.append(f"{rol}: {s}")
        if len(lst) > 8:
            _SOHBET[uid] = lst[-8:]


# ---------------------------------------------------------------------------
# 3. AKILLI EŞLEŞTİRME & MÜŞTERİ / KARTELA YARDIMCILARI
# ---------------------------------------------------------------------------
def _musteri_kayitlari(taze=False):
    df = _ws_df(ws_musteriler, MUSTERI_KOLONLARI, "musteriler", taze=taze)
    if df.empty:
        return []
    col_ad = next((c for c in df.columns if _norm(c) in ("firma adi", "firma", "musteri adi", "musteri", "unvan")), df.columns[0])
    col_mail = next((c for c in df.columns if _norm(c) in ("eposta", "e posta", "mail", "email")), None)
    col_tel = next((c for c in df.columns if _norm(c) in ("telefon", "tel", "gsm", "cep")), None)

    out, seen = [], set()
    for _, r in df.iterrows():
        ad = str(r.get(col_ad, "")).strip()
        k = _norm(ad)
        if not ad or k in ("firma adi", "musteri adi", "firma") or k in seen:
            continue
        seen.add(k)
        out.append((ad, str(r.get(col_mail, "")).strip() if col_mail else "", str(r.get(col_tel, "")).strip() if col_tel else ""))
    return out


def _eslestir_musteri(sorgu, max_aday=4):
    kayitlar = _musteri_kayitlari()
    qf = _norm(sorgu)
    if not qf or not kayitlar:
        return []
    q_kel = [w for w in qf.split() if len(w) >= 2]
    adaylar = []
    for ad, mail, _ in kayitlar:
        fn = _norm(ad)
        f_kel = [w for w in fn.split() if len(w) >= 2]
        if qf == fn:
            skor = 1.0
        elif fn in qf or qf in fn:
            skor = 0.96
        else:
            ortak = sum(1 for fw in f_kel if any(fw in qw or qw in fw for qw in q_kel))
            skor = max((ortak / len(f_kel) * 0.92) if f_kel else 0.0, SequenceMatcher(None, qf, fn).ratio())
        if skor >= 0.45:
            adaylar.append((round(skor, 3), ad, mail))
    adaylar.sort(key=lambda x: x[0], reverse=True)
    return adaylar[:max_aday]


def _eslestir_kartela(sorgu, df_krt, df_dep=None, max_aday=5):
    if df_krt.empty:
        return []
    krt = df_krt.copy()
    krt["renk_no"] = krt["renk_no"].astype(str).str.strip()
    krt = krt[krt["renk_no"] != ""].drop_duplicates("renk_no")

    stok_map = {}
    if df_dep is not None and not df_dep.empty:
        for r_no, grp in df_dep.groupby("renk_no"):
            stok_map[str(r_no).strip()] = (len(grp), float(grp["metre_num"].sum()))

    q_norm = _norm(sorgu)
    stop = {"ne", "kadar", "var", "kac", "top", "metre", "mt", "stok", "gonder", "ayir", "sevk", "et", "kumas", "renk", "depoda", "ekle", "ekleyelim", "giris", "yap", "depoya"}
    q_kel = [w for w in q_norm.split() if w and w not in stop]
    if not q_kel:
        return []

    adaylar = []
    for _, r in krt.iterrows():
        r_no, k_ad, r_ad = r["renk_no"], str(r.get("kalite_ad", "")).strip(), str(r.get("renk_adi", "")).strip()
        tam_kel = _norm(f"{r_no} {k_ad} {r_ad}").split()
        if _norm(r_no) == q_norm:
            skor = 1.0
        else:
            skorlar = []
            for qw in q_kel:
                if qw in tam_kel:
                    skorlar.append(1.0)
                elif any(qw in tw or tw in qw for tw in tam_kel if len(qw) >= 3 and len(tw) >= 3):
                    skorlar.append(0.88)
                else:
                    skorlar.append(max([SequenceMatcher(None, qw, tw).ratio() for tw in tam_kel] or [0.0]))
            skor = sum(skorlar) / len(skorlar)
        if skor >= 0.52:
            t_ad, t_mt = stok_map.get(r_no, (0, 0.0))
            adaylar.append((round(skor, 3), r_no, k_ad, r_ad, t_ad, t_mt))

    adaylar.sort(key=lambda x: (x[0], x[4] > 0, x[5]), reverse=True)
    return adaylar[:max_aday]


# ---------------------------------------------------------------------------
# 4. SERİ SAYIM & EXCEL/CSV TOPLU AKTARIM
# ---------------------------------------------------------------------------
def _sayim_baslat(uid, renk_no="", kalite_ad="", renk_adi="", sorgu="", raf_no="", durum="Depoda"):
    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
    toplar_baslik_kontrol()
    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela", taze=True)

    r_no, k_ad, r_ad = _buyuk(renk_no), _buyuk(kalite_ad), _buyuk(renk_adi)
    yeni_acildi = False

    if r_no and not df_krt.empty:
        esl = df_krt[df_krt["renk_no"].astype(str).str.strip().apply(_buyuk) == r_no]
        if not esl.empty:
            k_ad = str(esl.iloc[0].get("kalite_ad", "")).strip() or k_ad
            r_ad = str(esl.iloc[0].get("renk_adi", "")).strip() or r_ad
        elif k_ad:
            ws_kartela.append_row([metin_hucre_temizle(r_no), metin_hucre_temizle(k_ad), metin_hucre_temizle(r_ad), ""], value_input_option="USER_ENTERED")
            _cache_temizle("kartela")
            yeni_acildi = True
        else:
            return f"⚠️ `{r_no}` kartelada yok. Yeni açmak için:\n`sayım aç: {r_no} | KALİTE ADI | RENK ADI | RAF`"
    elif not r_no:
        aday = _eslestir_kartela(sorgu or f"{k_ad} {r_ad}", df_krt, max_aday=1)
        if not aday:
            return f"⚠️ *'{sorgu or k_ad}'* kartelada bulunamadı.\nYeni açmak için: `sayım aç: RENKNO | KALİTE ADI | RENK ADI | RAF`"
        _, r_no, k_ad, r_ad, _, _ = aday[0]

    df_t = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=True)
    son_id = int(pd.to_numeric(df_t["id"], errors="coerce").max()) if not df_t.empty else 0
    durum_t = "Hatalı" if str(durum).strip().lower().startswith("hat") else "Depoda"

    with _KILIT:
        _SAYIM_OTURUM[uid] = {
            "renk_no": r_no,
            "kalite_ad": k_ad,
            "renk_adi": r_ad,
            "raf_no": _buyuk(raf_no),
            "durum": durum_t,
            "son_id": son_id,
            "toplam_top": 0,
            "toplam_mt": 0.0,
            "son_parti": None,
        }

    ek = " _(Yeni kartela açıldı)_" if yeni_acildi else ""
    return (
        f"🟢 *SERİ SAYIM MODU AÇILDI*{ek}\n"
        f"• *Kartela:* `{r_no}` — *{k_ad} {r_ad}*\n"
        f"• *Raf / Havuz:* `{_buyuk(raf_no) or '-'}` • *{durum_t}*\n"
        f"────────────────────\n"
        f"Metreleri peş peşe yazın/okuyun (`52.4, 48, 55.2`).\n"
        f"• Raf/Renk değiştir: `raf B2` / `renk 5322`\n"
        f"• Geri al: `geri al` | Bitir: `sayım kapat`"
    )


def _sayim_parti_ekle(uid, metreler, kullanici="Telegram Sayım"):
    with _KILIT:
        ot = _SAYIM_OTURUM.get(uid)
    if not ot:
        return "⚠️ Aktif sayım oturumu yok.", None

    gecerli = [round(float(m), 2) for m in metreler if float(m) > 0]
    if not gecerli:
        return "⚠️ Geçerli metre bulunamadı.", None

    parti_mt = round(sum(gecerli), 2)
    yid = _yedek_al(uid, f"Seri Sayım ({ot['renk_no']}: +{len(gecerli)} Top / {parti_mt:,.2f} mt)", ["toplar"])
    zaman, tarih = _damga(), _simdi().strftime("%d.%m.%Y")
    bas_id = ot["son_id"]
    cur_id = bas_id

    satirlar = []
    for mt in gecerli:
        cur_id += 1
        satirlar.append([
            cur_id, ot["renk_no"], "Depo Sayım", "-", tr_sayi_yaz(mt), tr_sayi_yaz(0.0),
            ot["durum"], "", kullanici, zaman, metin_hucre_temizle(ot["raf_no"]), f"[{tarih} Seri Sayım]",
        ])

    ws_toplar.append_rows(satirlar, value_input_option="USER_ENTERED")
    _cache_temizle("toplar")

    with _KILIT:
        ot["son_id"] = cur_id
        ot["toplam_top"] += len(gecerli)
        ot["toplam_mt"] = round(ot["toplam_mt"] + parti_mt, 2)
        ot["son_parti"] = {"bas": bas_id + 1, "bit": cur_id, "adet": len(gecerli), "mt": parti_mt, "yid": yid}
        t_top, t_mt = ot["toplam_top"], ot["toplam_mt"]

    return (
        f"✅ *+{len(gecerli)} Top ({parti_mt:,.2f} mt)* → `#{bas_id + 1}..#{cur_id}`\n"
        f"📦 `{ot['renk_no']}` {ot['kalite_ad']} {ot['renk_adi']} | Raf: `{ot['raf_no'] or '-'}`\n"
        f"📊 Oturum Toplamı: *{t_top} Top* • *{t_mt:,.2f} mt*",
        _geri_al_markup(yid),
    )


def _sayim_geri_al(uid):
    with _KILIT:
        ot = _SAYIM_OTURUM.get(uid)
        parti = ot.get("son_parti") if ot else None
    if not parti:
        return None

    sil_idler = {str(i) for i in range(parti["bas"], parti["bit"] + 1)}
    tum = ws_toplar.get_all_values()
    if len(tum) > 1:
        ws_toplar.clear()
        ws_toplar.update("A1", [tum[0]] + [r for r in tum[1:] if str(r[0]).strip() not in sil_idler], value_input_option="USER_ENTERED")
        _cache_temizle("toplar")

    with _KILIT:
        ot["son_id"] = parti["bas"] - 1
        ot["toplam_top"] = max(0, ot["toplam_top"] - parti["adet"])
        ot["toplam_mt"] = round(max(0.0, ot["toplam_mt"] - parti["mt"]), 2)
        if parti.get("yid"):
            _YEDEKLER.pop(parti["yid"], None)
        ot["son_parti"] = None

    return f"↩️ *Geri Alındı:* Son *{parti['adet']} Top* ({parti['mt']:,.2f} mt) silindi."


def _excel_sayim_hazirla(dosya_bytes, dosya_adi):
    try:
        df = pd.read_csv(io.BytesIO(dosya_bytes)) if dosya_adi.lower().endswith(".csv") else pd.read_excel(io.BytesIO(dosya_bytes))
    except Exception as e:
        return None, None, f"❌ Dosya okunamadı: `{e}`"

    if df.empty:
        return None, None, "⚠️ Dosya boş."

    kmap = {_norm(c): c for c in df.columns}
    c_rno = next((kmap[k] for k in ("renk no", "renk kodu", "kod", "kartela", "renk_no") if k in kmap), None)
    c_kal = next((kmap[k] for k in ("kalite", "kalite adi", "kalite ad", "kumas", "kalite_ad") if k in kmap), None)
    c_rad = next((kmap[k] for k in ("renk", "renk adi", "renk ad", "renk_adi") if k in kmap), None)
    c_mt = next((kmap[k] for k in ("metre", "mt", "metraj", "uzunluk") if k in kmap), None)
    c_kg = next((kmap[k] for k in ("kg", "kilo", "agirlik") if k in kmap), None)
    c_raf = next((kmap[k] for k in ("raf", "raf no", "raf_no", "konum") if k in kmap), None)
    c_dur = next((kmap[k] for k in ("durum", "havuz", "kalite durumu") if k in kmap), None)

    if not c_mt or (not c_rno and not c_kal):
        return None, None, "⚠️ Dosyada `metre` ve `renk_no` (veya `kalite_ad`) kolonları bulunmalıdır."

    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela", taze=True)
    kodlar = set(df_krt["renk_no"].astype(str).str.strip().apply(_buyuk).tolist()) if not df_krt.empty else set()

    yeni_krt, satirlar, top_mt, atlanan = [], [], 0.0, 0
    for _, row in df.iterrows():
        mt = sayi_temizle(row.get(c_mt, 0))
        if mt <= 0:
            continue
        r_no = _buyuk(row.get(c_rno, "")).removesuffix(".0") if c_rno else ""
        k_ad = _buyuk(row.get(c_kal, "")) if c_kal else ""
        r_ad = _buyuk(row.get(c_rad, "")) if c_rad else ""

        if not r_no and (k_ad or r_ad):
            aday = _eslestir_kartela(f"{k_ad} {r_ad}", df_krt, max_aday=1)
            if aday and aday[0][0] >= 0.70:
                r_no = _buyuk(aday[0][1])
        if not r_no:
            atlanan += 1
            continue

        if r_no not in kodlar:
            kodlar.add(r_no)
            yeni_krt.append([metin_hucre_temizle(r_no), metin_hucre_temizle(k_ad or "TANIMSIZ KALİTE"), metin_hucre_temizle(r_ad), ""])

        top_mt += mt
        satirlar.append({
            "renk_no": r_no,
            "metre": round(mt, 2),
            "kg": round(sayi_temizle(row.get(c_kg, 0)), 2) if c_kg else 0.0,
            "durum": "Hatalı" if (c_dur and str(row.get(c_dur, "")).strip().lower().startswith("hat")) else "Depoda",
            "raf_no": _buyuk(row.get(c_raf, "")) if c_raf else "",
        })

    if not satirlar:
        return None, None, "⚠️ Aktarılacak geçerli satır bulunamadı."

    ek = f"\n• *Atlanan (Kodsuz):* {atlanan}" if atlanan else ""
    ozet = (
        f"📥 *TOPLU SAYIM DOSYASI ONAYI*\n"
        f"• *Dosya:* `{dosya_adi}`\n"
        f"• *Eklenecek:* *{len(satirlar)} Top* • *{top_mt:,.2f} mt*\n"
        f"• *Yeni Kartela:* *{len(yeni_krt)} Adet*{ek}"
    )
    return _onay_karti_olustur(
        {"tip": "excel_sayim", "dosya": dosya_adi, "yeni_krt": yeni_krt, "satirlar": satirlar, "top_mt": round(top_mt, 2)},
        ozet,
        "✅ Onayla & Stoğa Aktar",
    )


# ---------------------------------------------------------------------------
# 5. RAPORLAR & GÖRSEL ÜRETİMİ (SALT OKUNUR)
# ---------------------------------------------------------------------------
def _stok_ozeti(arama=""):
    dep = _toplar_zengin_df()
    if dep.empty:
        return "Depoda kayıtlı top bulunmuyor."
    dep = dep[dep["durum"].astype(str).str.strip() == "Depoda"].copy()

    q = _norm(arama)
    if q and q not in ("tumu", "hepsi", "ozet", "stok", "stoklar", "guncel stok", "stok listesi", "guncel stok listesi"):
        for k in q.split():
            dep = dep[
                dep["kalite_ad"].apply(lambda x: k in _norm(x))
                | dep["renk_no"].apply(lambda x: k in _norm(x))
                | dep["renk_adi"].apply(lambda x: k in _norm(x))
            ]
    if dep.empty:
        return f"'{arama}' için depoda hazır stok bulunamadı."

    grp = dep.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False).agg(
        top=("id", "count"), mt=("metre_num", "sum")
    ).sort_values(["kalite_ad", "renk_no"])

    satirlar = [f"• *{r['kalite_ad']}* — `{r['renk_no']} {r['renk_adi']}`: *{int(r['top'])} Top* ({float(r['mt']):,.2f} mt)" for _, r in grp.head(35).iterrows()]
    return f"📦 *ANLIK DEPO STOĞU* ({arama.strip() or 'Tümü'})\nToplam: *{int(grp['top'].sum())} Top* • *{float(grp['mt'].sum()):,.2f} mt*\n────────────────────\n" + "\n".join(satirlar)


def _top_listesi(renk_no="", sorgu="", top_idleri=None, durum="Depoda"):
    idler = [int(x) for x in (top_idleri or []) if str(x).strip().isdigit()]
    hedef_dur = "Hatalı" if str(durum).strip().lower().startswith("hat") else "Depoda"

    # Eğer sağlam havuz için hiçbir filtre belirtilmediyse doğrudan genel stok özetini döndür
    if hedef_dur == "Depoda" and not idler and not str(renk_no or "").strip() and not str(sorgu or "").strip():
        return _stok_ozeti("")

    df = _toplar_zengin_df()
    if df.empty:
        return "Kayıtlı top bulunmuyor."
    dep = df[df["durum"].astype(str).str.strip() == hedef_dur].copy()
    if dep.empty:
        return f"{hedef_dur} havuzunda top bulunmuyor."

    if idler:
        sec = dep[dep["id_num"].isin(idler)]
    elif hedef_dur == "Hatalı" and not renk_no and not sorgu:
        sec = dep
    else:
        r_no = str(renk_no or "").strip()
        if r_no and r_no in dep["renk_no"].values:
            sec = dep[dep["renk_no"] == r_no]
        else:
            df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
            aday = _eslestir_kartela(sorgu or r_no, df_krt, dep, max_aday=1)
            if not aday:
                return f"'{sorgu or r_no}' için {hedef_dur} havuzunda top bulunamadı."
            sec = dep[dep["renk_no"] == aday[0][1]]

    if sec.empty:
        return "Eşleşen top bulunamadı."

    sec = sec.sort_values("id_num")
    ilk = sec.iloc[0]
    baslik_ad = f"{ilk['kalite_ad']} — `{ilk['renk_no']}` {ilk['renk_adi']}" if sec["renk_no"].nunique() == 1 else f"{hedef_dur} Havuzu Top Listesi"
    satirlar = []
    for i, (_, r) in enumerate(sec.iterrows(), 1):
        ek = []
        if sec["renk_no"].nunique() > 1:
            ek.append(f"{r['kalite_ad']} {r['renk_no']} {r['renk_adi']}".strip())
        if float(r["kg_num"]) > 0:
            ek.append(f"{float(r['kg_num']):.2f} kg")
        if str(r.get("raf_no", "")).strip():
            ek.append(f"Raf:{r['raf_no']}")
        if hedef_dur == "Hatalı" and str(r.get("konum_notu", "")).strip():
            ek.append(str(r["konum_notu"]).strip())
        satirlar.append(f"{i}. Top `#{int(r['id_num'])}` — *{float(r['metre_num']):.2f} mt*" + (f" _({', '.join(ek)})_" if ek else ""))

    return (
        f"📋 *{baslik_ad}*\nToplam: *{len(sec)} Top* • *{float(sec['metre_num'].sum()):,.2f} mt*\n────────────────────\n"
        + "\n".join(satirlar)
    )


def _hazir_stok_gorseli(filtre="", haric=""):
    dep = _toplar_zengin_df()
    if dep.empty:
        return None, "Depoda kayıtlı top bulunmuyor."
    dep = dep[dep["durum"].astype(str).str.strip() == "Depoda"].copy()

    q = _norm(filtre)
    if q and q not in ("tumu", "hepsi", "hazir", "stok", "gorsel", "gorseli"):
        for k in q.split():
            dep = dep[dep["kalite_ad"].apply(lambda x: k in _norm(x)) | dep["renk_no"].apply(lambda x: k in _norm(x)) | dep["renk_adi"].apply(lambda x: k in _norm(x))]

    hq = _norm(haric)
    if hq and not dep.empty:
        for parca in [p.strip() for p in re.split(r"[,;/]+", hq) if p.strip()]:
            m = pd.Series(True, index=dep.index)
            for k in parca.split():
                m &= dep["kalite_ad"].apply(lambda x: k in _norm(x)) | dep["renk_no"].apply(lambda x: k in _norm(x)) | dep["renk_adi"].apply(lambda x: k in _norm(x))
            dep = dep[~m]

    if dep.empty:
        return None, "Filtreye uygun hazır stok bulunamadı."

    ozet = (
        dep.groupby(["kalite_ad", "renk_no", "renk_adi"], as_index=False)
        .agg(Top=("id", "count"), Metre=("metre_num", "sum"), Kg=("kg_num", "sum"))
        .sort_values(["kalite_ad", "Metre"], ascending=[True, False])
        .reset_index(drop=True)
    )
    png = stok_katalog_gorseli_olustur(ozet)
    return png, f"🖼️ *Hazır Stok Görseli* ({int(ozet['Top'].sum())} Top • {float(ozet['Metre'].sum()):,.2f} mt)"


def _musteri_listesi(arama=""):
    mus = _musteri_kayitlari()
    if not mus:
        return "Kayıtlı müşteri bulunmuyor."
    q = _norm(arama)
    filtreli = mus if (not q or q in ("tumu", "hepsi", "musteri", "musteriler", "cari", "liste")) else [m for m in mus if q in _norm(m[0])]
    if not filtreli:
        return f"'{arama}' ile eşleşen müşteri bulunamadı."
    satirlar = [f"{i}. *{ad}*" + (f" _({', '.join(x for x in (tel, mail) if x)})_" if (tel or mail) else "") for i, (ad, mail, tel) in enumerate(filtreli, 1)]
    return f"🏢 *KAYITLI MÜŞTERİLER ({len(filtreli)} Firma)*\n────────────────────\n" + "\n".join(satirlar)


def _musteri_mutabakat(firma="", donem="", kumas=""):
    df_svk = _ws_df(ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat")
    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
    if df_svk.empty:
        return "Sevkiyat veya iade kaydı bulunmuyor."

    fkol = _svk_firma_kolonu(df_svk)
    df_svk["mt_num"] = df_svk["metre"].apply(sayi_temizle)
    df_svk["fis_u"] = df_svk["fis_no"].astype(str).str.strip().str.upper()
    df_svk["firma_s"] = df_svk[fkol].astype(str).str.strip()
    df_svk["tar_s"] = df_svk["tarih"].astype(str).str.strip()
    df_svk["rno_s"] = df_svk["renk_no"].astype(str).str.strip()

    krt_map = {str(r["renk_no"]).strip(): f"{r.get('kalite_ad', '')} {r.get('renk_adi', '')}".strip() for _, r in df_krt.iterrows()} if not df_krt.empty else {}
    df_svk["kumas_s"] = df_svk["rno_s"].map(krt_map).fillna(df_svk["rno_s"])

    dq = str(donem or "tumu").strip().lower()
    if dq not in ("tumu", "hepsi", "all"):
        df_svk = df_svk[df_svk["tar_s"].str.endswith(dq)]

    gercek_firma = ""
    if firma and _norm(firma) not in ("tumu", "hepsi", "musteriler", "firmalar", "kimlere"):
        aday = _eslestir_musteri(firma, max_aday=1)
        if aday and aday[0][0] >= 0.55:
            gercek_firma = aday[0][1]
            df_svk = df_svk[df_svk["firma_s"].apply(_norm) == _norm(gercek_firma)]
        else:
            gercek_firma = firma
            df_svk = df_svk[df_svk["firma_s"].apply(lambda x: _norm(firma) in _norm(x))]

    kq = _norm(kumas)
    if kq and kq not in ("tumu", "hepsi", "kumas", "stok", "liste"):
        for w in kq.split():
            df_svk = df_svk[df_svk["kumas_s"].apply(lambda x: w in _norm(x)) | df_svk["rno_s"].apply(lambda x: w in _norm(x))]

    if df_svk.empty:
        return "Belirtilen kriterlere uygun sevkiyat/iade hareketi bulunamadı."

    df_svk["iade"] = df_svk["fis_u"].str.startswith("IADE") | (df_svk["mt_num"] < 0)
    if gercek_firma:
        s_df, i_df = df_svk[~df_svk["iade"]], df_svk[df_svk["iade"]]
        s_mt, i_mt = float(s_df["mt_num"].sum()), abs(float(i_df["mt_num"].sum()))
        satirlar = [
            f"• `{tar}` | *{'↩️ İADE' if iade else '📤 SEVK'}* (`{fno}`) — *{krt_map.get(rno, rno)}* (`{rno}`): *{len(g)} Top* ({abs(float(g['mt_num'].sum())):,.2f} mt)"
            for (fno, tar, iade, rno), g in df_svk.groupby(["fis_no", "tar_s", "iade", "rno_s"], sort=False)
        ]
        return (
            f"📊 *MUTABAKAT: {gercek_firma}*\n"
            f"📤 Sevk: *{len(s_df)} Top* ({s_mt:,.2f} mt) | ↩️ İade: *{len(i_df)} Top* ({i_mt:,.2f} mt) | ⚖️ Net: *{(s_mt - i_mt):,.2f} mt*\n"
            f"────────────────────\n" + "\n".join(satirlar[:40])
        )

    satirlar = []
    for fad, g in df_svk.groupby("firma_s"):
        s_mt = float(g[~g["iade"]]["mt_num"].sum())
        i_mt = abs(float(g[g["iade"]]["mt_num"].sum()))
        satirlar.append(f"🏢 *{fad}*: Sevk *{s_mt:,.2f} mt* | İade *{i_mt:,.2f} mt* | Net *{(s_mt - i_mt):,.2f} mt*")
    return "📊 *MÜŞTERİ SEVKİYAT DAĞILIMI*\n────────────────────\n" + "\n".join(satirlar)


def _gecmis_fis_pdf(fis_no):
    df_svk = _ws_df(ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat")
    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
    df_top = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar")
    if df_svk.empty or not fis_no:
        return None, None, "Fiş bulunamadı."

    esl = df_svk[df_svk["fis_no"].astype(str).str.strip().str.upper() == fis_no.strip().upper()]
    if esl.empty:
        return None, None, f"`{fis_no}` numaralı fiş bulunamadı."

    fkol = _svk_firma_kolonu(esl)
    krt_map = {str(r["renk_no"]).strip(): (str(r.get("kalite_ad", "")).strip(), str(r.get("renk_adi", "")).strip()) for _, r in df_krt.iterrows()} if not df_krt.empty else {}
    brk_map = {str(r["id"]).strip(): barkod_temizle(r.get("barkod", "")) for _, r in df_top.iterrows()} if (not df_top.empty and "barkod" in df_top.columns) else {}

    rows = []
    for _, r in esl.iterrows():
        rno = str(r.get("renk_no", "")).strip()
        kad, rad = krt_map.get(rno, ("", ""))
        rows.append({
            "Barkod": brk_map.get(str(r.get("top_id", "")).strip(), ""),
            "Kalite Adı": kad,
            "Renk No": rno,
            "Renk Adı": rad,
            "Metre (mt)": abs(sayi_temizle(r.get("metre", 0))),
            "Kilo (kg)": abs(sayi_temizle(r.get("kg", 0))),
        })

    firma = str(esl.iloc[0].get(fkol, "")).strip()
    tarih = str(esl.iloc[0].get("tarih", "")).strip()
    pdf = pdf_olustur(pd.DataFrame(rows), fis_no, firma, tarih)
    temiz_f = "".join(c if c.isalnum() or c in (" ", "-", "_") else "_" for c in firma).strip()
    return f"Ceki_Listesi_{fis_no}_{temiz_f}.pdf", pdf, f"📄 *{firma}* — Çeki Listesi (`{fis_no}`)"


# ---------------------------------------------------------------------------
# 6. ONAYLI İŞLEM HAZIRLAYICILAR
# ---------------------------------------------------------------------------
def _stok_ekle_hazirla(renk_no, sorgu, metreler, durum="Depoda", raf_no="", tedarikci="Depo Giriş", aciklama=""):
    gecerli = [round(float(sayi_temizle(m)), 2) for m in (metreler or []) if sayi_temizle(m) > 0]
    if not gecerli:
        return None, None, "⚠️ Eklenecek top metrelerini belirtin (Örn: `5321 siyah 48.5, 52, 49.2`)."

    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela", taze=True)
    r_no = _buyuk(renk_no)
    k_ad, r_ad = "", ""

    if r_no and not df_krt.empty:
        esl = df_krt[df_krt["renk_no"].astype(str).str.strip().apply(_buyuk) == r_no]
        if not esl.empty:
            k_ad = str(esl.iloc[0].get("kalite_ad", "")).strip()
            r_ad = str(esl.iloc[0].get("renk_adi", "")).strip()

    if not k_ad:
        adaylar = _eslestir_kartela(sorgu or r_no, df_krt, max_aday=4)
        if not adaylar:
            return None, None, f"⚠️ Kartelada '{sorgu or r_no}' bulunamadı."
        if len(adaylar) > 1 and adaylar[0][0] < 0.92:
            sid = uuid.uuid4().hex[:10]
            with _KILIT:
                _BEKLEYEN[sid] = {"tip": "stok_ekle_secim", "metreler": gecerli, "durum": durum, "raf_no": raf_no, "tedarikci": tedarikci, "aciklama": aciklama}
            m = types.InlineKeyboardMarkup()
            for _, rn, ka, ra, _, _ in adaylar:
                m.row(types.InlineKeyboardButton(f"{rn} • {ka} {ra}".strip()[:48], callback_data=f"eklerenk_{sid}_{rn}"))
            m.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{sid}"))
            return sid, m, f"*'{sorgu or r_no}'* için hangi kartelaya top eklenecek?"
        _, r_no, k_ad, r_ad, _, _ = adaylar[0]

    durum_t = "Hatalı" if str(durum).strip().lower().startswith("hat") else "Depoda"
    ozet = (
        f"➕ *STOĞA YENİ TOP EKLEME ONAYI*\n"
        f"• *Kartela:* `{r_no}` — *{k_ad} {r_ad}*\n"
        f"• *Havuz / Raf:* {durum_t} / `{_buyuk(raf_no) or '-'}`\n"
        f"• *Miktar:* *{len(gecerli)} Top* • *{sum(gecerli):,.2f} mt*\n"
        f"• *Metreler:* `{', '.join(f'{x:.2f}m' for x in gecerli)}`"
    )
    return _onay_karti_olustur(
        {"tip": "manuel_stok_ekle", "renk_no": r_no, "kalite_ad": k_ad, "renk_adi": r_ad, "metreler": gecerli, "durum": durum_t, "raf_no": _buyuk(raf_no), "tedarikci": tedarikci or "Depo Giriş", "aciklama": aciklama},
        ozet,
        "✅ Onayla & Stoğa Ekle",
    )


def _sevkiyat_hazirla(firma_sorgu, sorgu, adet, ambar="", zorunlu_rno=None, zorunlu_firma=None, zorunlu_idler=None):
    idler = [int(x) for x in (zorunlu_idler or []) if str(x).strip().isdigit()]
    if (not firma_sorgu and not zorunlu_firma) or (not idler and not sorgu and not zorunlu_rno and adet <= 0):
        return None, None, "⚠️ Müşteri adı ve sevk edilecek kumaş/top bilgisini belirtin."

    dep = _toplar_zengin_df(taze=True)
    dep = dep[dep["durum"].astype(str).str.strip() == "Depoda"].copy() if not dep.empty else dep
    if dep.empty:
        return None, None, "Depoda hazır top bulunmuyor."

    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
    df_svk = _ws_df(ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat", taze=True)

    if zorunlu_firma:
        gercek_firma = zorunlu_firma
        eposta = next((m[1] for m in _musteri_kayitlari() if m[0] == zorunlu_firma), "")
    else:
        m_aday = _eslestir_musteri(firma_sorgu)
        if m_aday and m_aday[0][0] >= 0.85:
            gercek_firma, eposta = m_aday[0][1], m_aday[0][2]
        elif m_aday:
            sid = uuid.uuid4().hex[:10]
            with _KILIT:
                _BEKLEYEN[sid] = {"tip": "sevk_mus_secim", "sorgu": sorgu, "zorunlu_rno": zorunlu_rno, "zorunlu_idler": idler, "adet": adet, "ambar": ambar, "adaylar": [m[1] for m in m_aday]}
            m = types.InlineKeyboardMarkup()
            for i, (_, mad, _) in enumerate(m_aday):
                m.row(types.InlineKeyboardButton(f"🏢 {mad}"[:48], callback_data=f"svkmus_{sid}_{i}"))
            m.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{sid}"))
            return sid, m, f"*'{firma_sorgu}'* için kayıtlı müşteriyi seçin:"
        else:
            gercek_firma, eposta = firma_sorgu, ""

    if idler:
        sec = dep[dep["id_num"].isin(idler)].sort_values("id_num")
        if sec.empty:
            return None, None, f"Belirtilen toplar ({idler}) depoda hazır değil."
    else:
        rno = str(zorunlu_rno or "").strip()
        if rno and rno in dep["renk_no"].values:
            aday_t = dep[dep["renk_no"] == rno]
        else:
            k_aday = _eslestir_kartela(sorgu or rno, df_krt, dep)
            if not k_aday:
                return None, None, f"*'{sorgu}'* ile eşleşen kumaş bulunamadı."
            if len(k_aday) > 1 and k_aday[0][0] < 0.96:
                sid = uuid.uuid4().hex[:10]
                with _KILIT:
                    _BEKLEYEN[sid] = {"tip": "sevk_renk_secim", "firma": gercek_firma, "adet": adet, "ambar": ambar}
                m = types.InlineKeyboardMarkup()
                for _, rn, ka, ra, tad, tmt in k_aday:
                    m.row(types.InlineKeyboardButton(f"{rn} • {ka} {ra} ({tad} Top / {tmt:.0f}m)".strip()[:50], callback_data=f"svksec_{sid}_{rn}"))
                m.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{sid}"))
                return sid, m, f"*'{sorgu}'* için kartela seçin:"
            aday_t = dep[dep["renk_no"] == k_aday[0][1]]

        aday_t = aday_t.sort_values("id_num")
        adet = len(aday_t) if adet <= 0 else adet
        if len(aday_t) < adet:
            return None, None, f"Depoda bu renkten *{len(aday_t)} Top* var (istenen: *{adet} Top*)."
        sec = aday_t.head(adet)

    fis_no = sonraki_fis_no_getir(df_svk)
    detay = [f"• Top `#{int(r['id_num'])}` — {r['kalite_ad']} ({r['renk_no']} {r['renk_adi']}) • *{float(r['metre_num']):.2f} mt*" for _, r in sec.iterrows()]
    ozet = (
        f"🚚 *SEVKİYAT ONAYI*\n"
        f"• *Müşteri:* {gercek_firma}\n"
        f"• *Fiş No:* `{fis_no}` | *Ambar:* {ambar or '-'}\n"
        f"• *Toplam:* *{len(sec)} Top* • *{float(sec['metre_num'].sum()):.2f} mt* • *{float(sec['kg_num'].sum()):.2f} kg*\n\n"
        + "\n".join(detay)
    )
    return _onay_karti_olustur(
        {"tip": "sevkiyat", "firma": gercek_firma, "eposta": eposta, "fis_no": fis_no, "ambar": ambar, "satirlar": sec.to_dict("records")},
        ozet,
        "✅ Sevkiyatı Onayla & PDF Gönder",
    )


def _hatali_satis_hazirla(firma_sorgu, top_idleri, sat_mt=0.0, ambar="", zorunlu_firma=None):
    idler = [int(x) for x in (top_idleri or []) if str(x).strip().isdigit()]
    if not idler or (not firma_sorgu and not zorunlu_firma):
        return None, None, "⚠️ Hatalı satış için Top ID ve müşteri adı belirtin."

    df = _toplar_zengin_df(taze=True)
    sec = df[(df["id_num"].isin(idler)) & (df["durum"].astype(str).str.strip().isin(["Hatalı", "Depoda"]))] if not df.empty else df
    if sec.empty:
        return None, None, f"Top ID ({idler}) Hatalı veya Depoda havuzunda bulunamadı."
    if sat_mt > 0 and len(sec) > 1:
        return None, None, "⚠️ Parça kesim satışını tek seferde bir top için belirtin."

    if zorunlu_firma:
        gercek_firma = zorunlu_firma
        eposta = next((m[1] for m in _musteri_kayitlari() if m[0] == zorunlu_firma), "")
    else:
        m_aday = _eslestir_musteri(firma_sorgu)
        if m_aday and m_aday[0][0] >= 0.85:
            gercek_firma, eposta = m_aday[0][1], m_aday[0][2]
        elif m_aday:
            sid = uuid.uuid4().hex[:10]
            with _KILIT:
                _BEKLEYEN[sid] = {"tip": "hatali_mus_secim", "idler": idler, "sat_mt": sat_mt, "ambar": ambar, "adaylar": [m[1] for m in m_aday]}
            m = types.InlineKeyboardMarkup()
            for i, (_, mad, _) in enumerate(m_aday):
                m.row(types.InlineKeyboardButton(f"🏢 {mad}"[:48], callback_data=f"hatmus_{sid}_{i}"))
            m.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{sid}"))
            return sid, m, f"*'{firma_sorgu}'* için kayıtlı müşteriyi seçin:"
        else:
            gercek_firma, eposta = firma_sorgu, ""

    kalemler, detay = [], []
    for _, r in sec.iterrows():
        tid, m_mt, m_kg = int(r["id_num"]), float(r["metre_num"]), float(r["kg_num"])
        if sat_mt > 0:
            if sat_mt > m_mt + 0.01:
                return None, None, f"⚠️ Top `#{tid}` metresi ({m_mt:.2f} mt), istenen ({sat_mt:.2f} mt) metreden az."
            s_mt = round(sat_mt, 2)
            k_mt = round(max(0.0, m_mt - s_mt), 2)
            s_kg = round(m_kg * (s_mt / m_mt), 2) if m_mt > 0 else 0.0
            k_kg = round(max(0.0, m_kg - s_kg), 2)
        else:
            s_mt, k_mt, s_kg, k_kg = round(m_mt, 2), 0.0, round(m_kg, 2), 0.0

        tamami = k_mt <= 0.01
        kalemler.append({
            "id": str(tid), "renk_no": str(r["renk_no"]), "kalite_ad": str(r["kalite_ad"]), "renk_adi": str(r["renk_adi"]),
            "barkod": barkod_temizle(r.get("barkod", "")), "sevk_mt": s_mt, "kalan_mt": k_mt, "sevk_kg": s_kg, "kalan_kg": k_kg, "tamami": tamami,
        })
        detay.append(f"• Top `#{tid}` — {r['kalite_ad']} ({r['renk_no']}): *{s_mt:.2f} mt* ({'Tamamı' if tamami else f'Kalan {k_mt:.2f}m'})")

    fis_no = sonraki_fis_no_getir(_ws_df(ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat", taze=True))
    ozet = (
        f"⚠️ *HATALI HAVUZU SATIŞ ONAYI*\n"
        f"• *Müşteri:* {gercek_firma} | *Fiş:* `{fis_no}`\n"
        f"• *Toplam:* *{len(kalemler)} Parça/Top* • *{sum(k['sevk_mt'] for k in kalemler):.2f} mt*\n\n"
        + "\n".join(detay)
    )
    return _onay_karti_olustur(
        {"tip": "hatali_satis", "firma": gercek_firma, "eposta": eposta, "fis_no": fis_no, "ambar": ambar, "kalemler": kalemler},
        ozet,
        "✅ Satışı Onayla & PDF Gönder",
    )


def _iade_hazirla(firma, renk_no, sorgu, metreler, durum="Depoda", raf_no=""):
    gecerli = [round(float(sayi_temizle(m)), 2) for m in (metreler or []) if sayi_temizle(m) > 0]
    if not gecerli:
        return None, None, "⚠️ İade metrelerini belirtin."

    df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
    r_no = _buyuk(renk_no)
    k_ad, r_ad = "", ""
    if r_no and not df_krt.empty:
        esl = df_krt[df_krt["renk_no"].astype(str).str.strip().apply(_buyuk) == r_no]
        if not esl.empty:
            k_ad, r_ad = str(esl.iloc[0].get("kalite_ad", "")).strip(), str(esl.iloc[0].get("renk_adi", "")).strip()
    if not k_ad:
        aday = _eslestir_kartela(sorgu or r_no, df_krt, max_aday=1)
        if not aday:
            return None, None, f"⚠️ Kartelada '{sorgu or r_no}' bulunamadı."
        _, r_no, k_ad, r_ad, _, _ = aday[0]

    gercek_firma = firma.strip()
    if gercek_firma:
        ma = _eslestir_musteri(gercek_firma, max_aday=1)
        if ma and ma[0][0] >= 0.80:
            gercek_firma = ma[0][1]

    durum_t = "Hatalı" if str(durum).strip().lower().startswith("hat") else "Depoda"
    ozet = (
        f"↩️ *MÜŞTERİ İADE GİRİŞ ONAYI*\n"
        f"• *Müşteri:* {gercek_firma or '-'}\n"
        f"• *Kartela:* `{r_no}` — *{k_ad} {r_ad}* ({durum_t})\n"
        f"• *Miktar:* *{len(gecerli)} Top* • *{sum(gecerli):,.2f} mt* (`{', '.join(f'{x:.2f}m' for x in gecerli)}`)"
    )
    return _onay_karti_olustur(
        {"tip": "iade_ekle", "firma": gercek_firma, "renk_no": r_no, "kalite_ad": k_ad, "renk_adi": r_ad, "metreler": gecerli, "durum": durum_t, "raf_no": _buyuk(raf_no)},
        ozet,
        "✅ İadeyi Onayla & Kaydet",
    )


def _top_guncelle_hazirla(aksiyon, top_idleri, dus_mt=0.0, raf_no="", aciklama=""):
    idler = {str(int(x)) for x in (top_idleri or []) if str(x).strip().isdigit()}
    df = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=True)
    if not idler or df.empty:
        return None, None, "⚠️ Geçerli Top ID bulunamadı."

    esl = df[df["id"].astype(str).str.strip().isin(idler)]
    if esl.empty:
        return None, None, f"Top ID ({', '.join(sorted(idler))}) bulunamadı."

    satirlar = []
    for _, r in esl.iterrows():
        tid, mt, rno = str(r["id"]).strip(), sayi_temizle(r.get("metre", 0)), str(r.get("renk_no", "")).strip()
        if aksiyon == "numune_dus":
            if dus_mt <= 0 or dus_mt > mt:
                return None, None, f"⚠️ Top `#{tid}` metresi ({mt:.2f}m) düşüm ({dus_mt:.2f}m) için yetersiz."
            satirlar.append(f"• Top `#{tid}` (`{rno}`): {mt:.2f}m → *{mt - dus_mt:.2f}m*")
        elif aksiyon == "hatali_ayir":
            satirlar.append(f"• Top `#{tid}` (`{rno}`, {mt:.2f}m) → *Hatalı Havuzu*")
        elif aksiyon == "saglam_al":
            satirlar.append(f"• Top `#{tid}` (`{rno}`, {mt:.2f}m) → *Depoda (Sağlam)*")
        elif aksiyon == "raf_guncelle":
            satirlar.append(f"• Top `#{tid}` (`{rno}`, {mt:.2f}m) → Raf: *{_buyuk(raf_no)}*")

    basliklar = {"numune_dus": "✂️ NUMUNE / FİRE ONAYI", "hatali_ayir": "⚠️ HATALIYA AYIRMA ONAYI", "saglam_al": "✅ SAĞLAMA ALMA ONAYI", "raf_guncelle": "📍 RAF GÜNCELLEME ONAYI"}
    return _onay_karti_olustur(
        {"tip": "top_guncelle", "aksiyon": aksiyon, "idler": list(idler), "dus_mt": dus_mt, "raf_no": raf_no, "aciklama": aciklama},
        f"*{basliklar.get(aksiyon, 'İŞLEM ONAYI')}*\n" + "\n".join(satirlar),
        "✅ Onayla & Uygula",
    )


def _fis_onay_hazirla(iid, islem):
    t_mt = sum(sayi_temizle(t.get("metre", 0)) for t in islem["toplar"])
    t_kg = sum(sayi_temizle(t.get("kg", 0)) for t in islem["toplar"])
    onizleme = [f"{i}. `{sayi_temizle(t.get('metre', 0)):.2f}m`" for i, t in enumerate(islem["toplar"][:12], 1)]
    if len(islem["toplar"]) > 12:
        onizleme.append(f"_...+{len(islem['toplar']) - 12} top_")

    m = types.InlineKeyboardMarkup()
    if islem.get("renk_no"):
        etiket = f"{islem['renk_no']} — {islem.get('kartela_kalite', '')} {islem.get('kartela_renk_adi', '')}".strip()
        durum = f"{'💡 *Öneri:*' if islem.get('akilli_oneri') else '✅ *Kartela:*'} `{etiket}`"
        m.row(types.InlineKeyboardButton("✅ Bu Renkle Stoğa Ekle", callback_data=f"onay_{iid}"))
        m.row(
            types.InlineKeyboardButton("🔄 Başka Kartela Seç", callback_data=f"renksec_{iid}"),
            types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{iid}"),
        )
        m.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{iid}"))
    else:
        durum = "⚠️ Renk kodu kayıtlı değil. Kartela seçin veya yeni açın:"
        m.row(
            types.InlineKeyboardButton("📋 Karteladan Seç", callback_data=f"renksec_{iid}"),
            types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{iid}"),
        )
        m.row(types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{iid}"))

    ozet = (
        f"📋 *BOYAHANE FİŞİ OKUNDU (ONAY BEKLİYOR)*\n"
        f"• *Boyahane:* {islem['boyahane']} | *Kod:* `{islem.get('b_kod') or '-'}`\n"
        f"• *Miktar:* *{len(islem['toplar'])} Top* • *{t_mt:.2f} mt* • *{t_kg:.2f} kg*\n"
        f"• *Toplar:* {', '.join(onizleme)}\n\n{durum}"
    )
    return ozet, m


# ---------------------------------------------------------------------------
# 7. YAPAY ZEKA (DEEPSEEK & GEMINI) DOĞAL DİL MOTORU
# ---------------------------------------------------------------------------
def _sistem_baglami():
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_t = ex.submit(_toplar_zengin_df)
        f_k = ex.submit(_ws_df, ws_kartela, KARTELA_KOLONLARI, "kartela")
        f_s = ex.submit(_ws_df, ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat")
        f_m = ex.submit(_musteri_kayitlari)
        f_n = ex.submit(_hafiza_notlari)
        df_t, df_k, df_s, mus, notlar = f_t.result(), f_k.result(), f_s.result(), f_m.result(), f_n.result()

    krt_map = {str(r["renk_no"]).strip(): (str(r.get("kalite_ad", "")).strip(), str(r.get("renk_adi", "")).strip()) for _, r in df_k.iterrows()} if not df_k.empty else {}
    kartela_str = ", ".join(f"{k}:{v[0]} {v[1]}".strip() for k, v in krt_map.items())

    ozet, dep_det, hat_det = [], [], []
    if not df_t.empty:
        df_t = df_t.sort_values("id_num", ascending=False)
        dep = df_t[df_t["durum"].astype(str).str.strip() == "Depoda"]
        for rno, g in dep.groupby("renk_no"):
            ka, ra = krt_map.get(rno, ("", ""))
            ozet.append(f"{rno}|{ka} {ra}->{len(g)}Top({float(g['metre_num'].sum()):.1f}m)")
        for _, r in dep.head(45).iterrows():
            dep_det.append(f"ID:{int(r['id_num'])}|{r['kalite_ad']} {r['renk_no']} {r['renk_adi']}|{float(r['metre_num']):.1f}m|Raf:{r.get('raf_no') or '-'}")
        for _, r in df_t[df_t["durum"].astype(str).str.strip() == "Hatalı"].head(25).iterrows():
            hat_det.append(f"ID:{int(r['id_num'])}|{r['kalite_ad']} {r['renk_no']} {r['renk_adi']}|{float(r['metre_num']):.1f}m|{r.get('konum_notu', '')}")

    svk_det = []
    if not df_s.empty:
        fkol = _svk_firma_kolonu(df_s)
        for _, r in df_s.tail(20).iloc[::-1].iterrows():
            rno = str(r.get("renk_no", "")).strip()
            ka, ra = krt_map.get(rno, ("", ""))
            svk_det.append(f"Fis:{r.get('fis_no','')}|Tar:{r.get('tarih','')}|Mus:{r.get(fkol,'')}|{ka} {ra}({rno})|Top:{r.get('top_id','')}|{r.get('metre','')}m")

    simdi = _simdi()
    return (
        f"TARİH: {simdi.strftime('%d.%m.%Y %H:%M')}\n"
        f"HAFIZA: {' | '.join(notlar) or 'Yok'}\n"
        f"STOK ÖZET: {' ; '.join(ozet) or 'Boş'}\n"
        f"DEPODA SON TOPLAR: {' ; '.join(dep_det) or 'Yok'}\n"
        f"HATALI TOPLAR: {' ; '.join(hat_det) or 'Yok'}\n"
        f"SON SEVKİYATLAR: {' ; '.join(svk_det) or 'Yok'}\n"
        f"KARTELA: {kartela_str or 'Boş'}\n"
        f"MÜŞTERİLER ({len(mus)}): {', '.join(m[0] for m in mus) or 'Yok'}"
    )


def _ai_komut_coz(uid, ses_bytes=None, mime="audio/ogg", metin=None):
    ds_key = _secrets_den_deger_bul(["DEEPSEEK_API_KEY", "deepseek_api_key"])
    gm_key = _secrets_den_deger_bul(["GEMINI_API_KEY", "GOOGLE_API_KEY", "gemini_api_key"])
    if not ds_key and not gm_key:
        return None, "⚠️ Secrets kasasında `DEEPSEEK_API_KEY` veya `GEMINI_API_KEY` eksik."

    with _KILIT:
        gecmis = "\n".join(_SOHBET.get(uid, [])[-6:]) or "Yok"

    sistem = (
        "Sen Haccar Tekstil'in kıdemli depo müdürü ve akıllı ERP asistanısın. Patron (Emir Bey) ile sahadaki şef gibi doğal, net konuş.\n"
        "KURALLAR:\n"
        "1. Zamirli/eksik takip cümlelerinde ('peki bu ay?', 'kimlere sevk etmişiz', '2 top daha ekle', 'onu hatalıya ayır') SOHBET GEÇMİŞİNDEN konuyu devral.\n"
        "2. Genel depo/stok özeti istendiğinde ('stok listesi', 'güncel stok', 'depoda ne var') 'stok_ozeti' aksiyonunu seç; belirli bir rengin/kalitenin tek tek topları sorulursa 'top_listesi' seç.\n"
        "3. Top ID, fiş no, müşteri veya metre rakamı ASLA uydurma.\n"
        "4. Yalnızca tek bir JSON nesnesi döndür:\n"
        '{"transkript":"","aksiyon":"yanit_ver|stok_ozeti|son_islemi_geri_al|stok_ekle|sayim_baslat|hafiza_ogren|hazir_stok_gorseli|top_listesi|musteri_listesi|musteri_mutabakat|sevkiyat_hazirla|hatali_satis|iade_stok_ekle|numune_dus|hatali_ayir|saglam_al|raf_guncelle|fis_pdf_gonder|musteri_ekle|kartela_ekle|sevkiyat_iptal",'
        '"yanit_metni":"","kural_notu":"","kategori":"","arama_filtre":"","haric_filtre":"","donem_ay":"tumu","firma":"","telefon":"","eposta":"","adres":"","renk_no":"","kalite_ad":"","renk_adi":"","renk_veya_kalite":"","top_idleri":[],"satilacak_metre":0.0,"yeni_metreler":[],"hedef_durum":"Depoda","adet":0,"ambar":"","dusulecek_metre":0.0,"raf_no":"","aciklama":"","fis_no":""}\n\n'
        f"{_sistem_baglami()}\nSOHBET GEÇMİŞİ:\n{gecmis}"
    )

    parsed, hata, motor = None, None, ""
    if ses_bytes is not None:
        if not gm_key:
            return None, "⚠️ Ses için `GEMINI_API_KEY` gerekli."
        try:
            client = genai.Client(api_key=gm_key)
            resp = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=[sistem, gtypes.Part.from_bytes(data=ses_bytes, mime_type=mime)],
                config=gtypes.GenerateContentConfig(response_mime_type="application/json", temperature=0.1),
            )
            parsed, motor = json.loads(resp.text.strip()), "Gemini"
        except Exception as e:
            hata = e
    else:
        if ds_key:
            try:
                req = urllib.request.Request(
                    "https://api.deepseek.com/chat/completions",
                    data=json.dumps({
                        "model": "deepseek-chat",
                        "messages": [{"role": "system", "content": sistem}, {"role": "user", "content": metin}],
                        "response_format": {"type": "json_object"},
                        "temperature": 0.1,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {ds_key}"},
                )
                with urllib.request.urlopen(req, timeout=25) as r:
                    parsed = json.loads(json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"])
                    motor = "DeepSeek"
            except Exception as e:
                hata = e
        if parsed is None and gm_key:
            try:
                client = genai.Client(api_key=gm_key)
                resp = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=[sistem, f"Patronun mesajı: {metin}"],
                    config=gtypes.GenerateContentConfig(response_mime_type="application/json", temperature=0.1),
                )
                parsed, motor = json.loads(resp.text.strip()), "Gemini"
            except Exception as e:
                hata = e

    if parsed is None:
        raise RuntimeError(f"AI yanıt vermedi: {hata}")
    if isinstance(parsed, list):
        parsed = parsed[0] if parsed else {}
    parsed["_motor"] = motor
    _sohbet_ekle(uid, "Emir", parsed.get("transkript") or metin or "")
    return parsed, None


# ---------------------------------------------------------------------------
# 8. TELEGRAM BOT DÖNGÜSÜ & İŞLEYİCİLER
# ---------------------------------------------------------------------------
def _mesaj_gonder(bot, cid, mid, metin, markup=None, motor=""):
    imza = f"\n\n_⚡ {motor}_" if motor == "DeepSeek" else (f"\n\n_✨ {motor}_" if motor == "Gemini" else "")
    tam = f"{metin}{imza}"
    if len(tam) <= 3900:
        bot.edit_message_text(tam, chat_id=cid, message_id=mid, reply_markup=markup)
        return
    parcalar, cur = [], ""
    for s in tam.split("\n"):
        if len(cur) + len(s) + 1 > 3800:
            parcalar.append(cur)
            cur = s
        else:
            cur = f"{cur}\n{s}" if cur else s
    if cur:
        parcalar.append(cur)
    bot.edit_message_text(parcalar[0], chat_id=cid, message_id=mid)
    for i, p in enumerate(parcalar[1:], 1):
        bot.send_message(cid, p, reply_markup=markup if i == len(parcalar) - 1 else None)


def _bot_calistir(token, yetkili_idler):
    bot = telebot.TeleBot(token, parse_mode="Markdown", threaded=True, num_threads=4)

    def yetkili(msg):
        return bool(msg.from_user and msg.from_user.id in yetkili_idler)

    @bot.message_handler(commands=["start", "help", "yardim"])
    def cmd_start(msg):
        if not yetkili(msg):
            bot.reply_to(msg, f"⛔ Yetkisiz erişim. ID: `{msg.from_user.id}`")
            return
        bot.reply_to(
            msg,
            "🧵 *Haccar Tekstil Akıllı ERP Asistanı*\n\n"
            "• *Onay & Geri Al:* Tüm kayıt/sevkiyat işlemleri onay butonuyla çalışır; hata olursa *↩️ Son İşlemi Geri Al* veya `/gerial` ile tek dokunuşta geri alınır.\n"
            "• *Seri Sayım:* `sayım aç: 5321 | SÜPER TAFTA | SİYAH | A1` → metreleri yaz/oku → `sayım kapat`\n"
            "• *Doğal Dil & Ses:* _\"5321 siyaha 48.5, 52 ekle\"_, _\"Genç Ümit'e 4 top siyah süper tafta çıkalım\"_\n"
            "• `/stok` • `/gerial` • `/yenile`",
        )

    @bot.message_handler(commands=["gerial", "geri_al", "undo"])
    def cmd_gerial(msg):
        if yetkili(msg):
            b = bot.reply_to(msg, "⏳ Geri alınıyor...")
            bot.edit_message_text(_yedekten_geri_yukle(uid=msg.from_user.id), chat_id=msg.chat.id, message_id=b.message_id)

    @bot.message_handler(commands=["yenile", "tazele"])
    def cmd_yenile(msg):
        if yetkili(msg):
            _cache_temizle()
            bot.reply_to(msg, "🔄 Önbellek sıfırlandı.")

    @bot.message_handler(commands=["stok"])
    def cmd_stok(msg):
        if yetkili(msg):
            b = bot.reply_to(msg, "⏳ Sorgulanıyor...")
            _mesaj_gonder(bot, msg.chat.id, b.message_id, _stok_ozeti(msg.text.replace("/stok", "", 1).strip()))

    def _ai_yanit_uygula(msg, bekle, cozum, sesli=False):
        uid = msg.from_user.id
        motor = cozum.get("_motor", "")
        tr_metin = str(cozum.get("transkript", "")).strip()
        aks = str(cozum.get("aksiyon", "yanit_ver")).strip().lower()
        pre = f"🗣️ _\"{tr_metin}\"_\n\n" if (sesli and tr_metin) else ""
        k_adi = f"Telegram ({msg.from_user.first_name or 'Emir'})"

        if aks == "stok_ozeti":
            txt = _stok_ozeti(cozum.get("arama_filtre") or cozum.get("renk_veya_kalite") or cozum.get("renk_no") or "")
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "son_islemi_geri_al":
            yanit = _yedekten_geri_yukle(uid=uid)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + yanit, motor=motor)
            return

        if aks == "stok_ekle":
            _, m, txt = _stok_ekle_hazirla(
                cozum.get("renk_no", ""),
                cozum.get("renk_veya_kalite") or f"{cozum.get('kalite_ad', '')} {cozum.get('renk_adi', '')}",
                cozum.get("yeni_metreler") or [],
                cozum.get("hedef_durum", "Depoda"),
                cozum.get("raf_no", ""),
                aciklama=cozum.get("aciklama", ""),
            )
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "sayim_baslat":
            txt = _sayim_baslat(
                uid, cozum.get("renk_no", ""), cozum.get("kalite_ad", ""), cozum.get("renk_adi", ""),
                cozum.get("renk_veya_kalite", ""), cozum.get("raf_no", ""), cozum.get("hedef_durum", "Depoda"),
            )
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "hafiza_ogren":
            txt = _hafiza_ekle(cozum.get("kural_notu") or tr_metin, cozum.get("kategori", "Genel"), k_adi)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "musteri_mutabakat":
            txt = _musteri_mutabakat(
                cozum.get("firma", ""),
                cozum.get("donem_ay", ""),
                cozum.get("arama_filtre") or cozum.get("renk_no") or cozum.get("renk_veya_kalite") or "",
            )
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "hazir_stok_gorseli":
            png, txt = _hazir_stok_gorseli(cozum.get("arama_filtre", ""), cozum.get("haric_filtre", ""))
            _sohbet_ekle(uid, "Asistan", txt)
            if png:
                bot.edit_message_text(pre + txt, chat_id=msg.chat.id, message_id=bekle.message_id)
                bot.send_photo(msg.chat.id, photo=(f"Haccar_Stok_{_simdi().strftime('%Y%m%d')}.png", png))
            else:
                _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "sevkiyat_hazirla":
            _, m, txt = _sevkiyat_hazirla(
                cozum.get("firma", ""),
                cozum.get("renk_veya_kalite") or cozum.get("renk_no", ""),
                int(cozum.get("adet") or 0),
                cozum.get("ambar", ""),
                zorunlu_rno=cozum.get("renk_no") or None,
                zorunlu_idler=cozum.get("top_idleri") or [],
            )
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "hatali_satis":
            _, m, txt = _hatali_satis_hazirla(
                cozum.get("firma", ""), cozum.get("top_idleri") or [], float(cozum.get("satilacak_metre") or 0.0), cozum.get("ambar", "")
            )
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "iade_stok_ekle":
            _, m, txt = _iade_hazirla(
                cozum.get("firma", ""), cozum.get("renk_no", ""), cozum.get("renk_veya_kalite") or cozum.get("renk_no", ""),
                cozum.get("yeni_metreler") or [], cozum.get("hedef_durum", "Depoda"), cozum.get("raf_no", ""),
            )
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks in ("numune_dus", "hatali_ayir", "saglam_al", "raf_guncelle"):
            _, m, txt = _top_guncelle_hazirla(
                aks, cozum.get("top_idleri") or [], float(cozum.get("dusulecek_metre") or 0.0), cozum.get("raf_no", ""), cozum.get("aciklama", "")
            )
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "musteri_ekle":
            f = str(cozum.get("firma", "")).strip()
            if not f:
                _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + "⚠️ Firma adı belirtilmedi.", motor=motor)
                return
            _, m, txt = _onay_karti_olustur(
                {"tip": "musteri_ekle", "firma": f, "tel": cozum.get("telefon", ""), "mail": cozum.get("eposta", ""), "adres": cozum.get("adres", "")},
                f"🏢 *YENİ CARİ ONAYI*\n• *Firma:* *{f}*\n• *Tel:* {cozum.get('telefon') or '-'} | *Mail:* {cozum.get('eposta') or '-'}",
                "✅ Cariyi Kaydet",
            )
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "kartela_ekle":
            rn, ka, ra = _buyuk(cozum.get("renk_no", "")), _buyuk(cozum.get("kalite_ad", "")), _buyuk(cozum.get("renk_adi", ""))
            if not rn or not ka:
                _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + "⚠️ Renk No ve Kalite Adı gerekli.", motor=motor)
                return
            _, m, txt = _onay_karti_olustur(
                {"tip": "kartela_ekle", "renk_no": rn, "kalite_ad": ka, "renk_adi": ra},
                f"🎨 *YENİ KARTELA ONAYI*\n• *Kod:* `{rn}` — *{ka} {ra}*",
                "✅ Kartelaya Ekle",
            )
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "sevkiyat_iptal":
            fno = str(cozum.get("fis_no", "")).strip().upper()
            if not fno:
                _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + "⚠️ İptal edilecek fiş no belirtilmedi.", motor=motor)
                return
            _, m, txt = _onay_karti_olustur(
                {"tip": "sevkiyat_iptal", "fis_no": fno},
                f"🚨 *FİŞ İPTAL ONAYI*\n`{fno}` numaralı fiş silinecek ve toplar tekrar depoya alınacak.",
                "✅ İptali Onayla",
            )
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, markup=m, motor=motor)
            return

        if aks == "musteri_listesi":
            txt = _musteri_listesi(cozum.get("arama_filtre", ""))
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "top_listesi":
            dur = "Hatalı" if "hatal" in _norm(f"{tr_metin} {cozum.get('renk_veya_kalite', '')}") else cozum.get("hedef_durum", "Depoda")
            txt = _top_listesi(cozum.get("renk_no", ""), cozum.get("renk_veya_kalite", ""), cozum.get("top_idleri") or [], dur)
            _sohbet_ekle(uid, "Asistan", txt)
            _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        if aks == "fis_pdf_gonder":
            dad, pdf, txt = _gecmis_fis_pdf(cozum.get("fis_no", ""))
            if pdf:
                bot.edit_message_text(pre + txt, chat_id=msg.chat.id, message_id=bekle.message_id)
                bot.send_document(msg.chat.id, document=(dad, pdf))
            else:
                _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + txt, motor=motor)
            return

        yanit = str(cozum.get("yanit_metni", "")).strip() or "Ne yapmak istediğini biraz daha açar mısın?"
        _sohbet_ekle(uid, "Asistan", yanit)
        _mesaj_gonder(bot, msg.chat.id, bekle.message_id, pre + yanit, motor=motor)

    @bot.message_handler(content_types=["document"])
    def handle_doc(msg):
        if not yetkili(msg):
            return
        dad = str(getattr(msg.document, "file_name", "") or "").strip()
        if not (dad.lower().endswith(".xlsx") or dad.lower().endswith(".csv")):
            bot.reply_to(msg, "⚠️ Yalnızca `.xlsx` veya `.csv` sayım dosyaları desteklenir.")
            return
        b = bot.reply_to(msg, f"📥 `{dad}` okunuyor...")
        try:
            raw = bot.download_file(bot.get_file(msg.document.file_id).file_path)
            _, m, txt = _excel_sayim_hazirla(raw, dad)
            bot.edit_message_text(txt, chat_id=msg.chat.id, message_id=b.message_id, reply_markup=m)
        except Exception as e:
            bot.edit_message_text(f"❌ Dosya hatası: `{e}`", chat_id=msg.chat.id, message_id=b.message_id)

    @bot.message_handler(content_types=["voice", "audio"])
    def handle_voice(msg):
        if not yetkili(msg):
            return
        b = bot.reply_to(msg, "⏳ Ses dinleniyor...")
        try:
            sobj = msg.voice or msg.audio
            raw = bot.download_file(bot.get_file(sobj.file_id).file_path)
            cozum, hata = _ai_komut_coz(msg.from_user.id, ses_bytes=raw, mime=getattr(sobj, "mime_type", None) or "audio/ogg")
            if hata or not cozum:
                bot.edit_message_text(hata or "⚠️ Ses çözülemedi.", chat_id=msg.chat.id, message_id=b.message_id)
                return

            uid = msg.from_user.id
            tr_m = str(cozum.get("transkript", "")).strip()
            with _KILIT:
                aktif = uid in _SAYIM_OTURUM
            if aktif and tr_m:
                nt = _norm(tr_m)
                if nt in ("sayim kapat", "sayimi kapat", "bitir", "tamamla"):
                    with _KILIT:
                        ot = _SAYIM_OTURUM.pop(uid, None)
                    bot.edit_message_text(f"🗣️ _\"{tr_m}\"_\n\n🔴 *Sayım Kapatıldı:* *{ot['toplam_top']} Top* • *{ot['toplam_mt']:,.2f} mt*", chat_id=msg.chat.id, message_id=b.message_id)
                    return
                if nt in ("geri al", "son partiyi sil", "son islemi geri al"):
                    res = _sayim_geri_al(uid) or _yedekten_geri_yukle(uid=uid)
                    bot.edit_message_text(f"🗣️ _\"{tr_m}\"_\n\n{res}", chat_id=msg.chat.id, message_id=b.message_id)
                    return
                mt_list = _metre_listesi_cikar(tr_m)
                if mt_list:
                    res, m = _sayim_parti_ekle(uid, mt_list, f"Telegram ({msg.from_user.first_name or 'Emir'})")
                    bot.edit_message_text(f"🗣️ _\"{tr_m}\"_\n\n{res}", chat_id=msg.chat.id, message_id=b.message_id, reply_markup=m)
                    return

            _ai_yanit_uygula(msg, b, cozum, sesli=True)
        except Exception as e:
            bot.edit_message_text(f"❌ Ses hatası: `{e}`", chat_id=msg.chat.id, message_id=b.message_id)

    @bot.message_handler(content_types=["photo"])
    def handle_photo(msg):
        if not yetkili(msg):
            return
        b = bot.reply_to(msg, "🔍 Fiş okunuyor...")
        try:
            raw = bot.download_file(bot.get_file(msg.photo[-1].file_id).file_path)
            okunan = fisi_yapay_zeka_ile_oku(raw)
            toplar = [t for t in okunan.get("toplar", []) if sayi_temizle(t.get("metre", 0)) > 0]
            if not toplar:
                bot.edit_message_text("⚠️ Fiş üzerinde geçerli top satırı bulunamadı.", chat_id=msg.chat.id, message_id=b.message_id)
                return

            brk_list = [barkod_temizle(t.get("barkod", "")) for t in toplar if barkod_temizle(t.get("barkod", ""))]
            if (len(brk_list) >= 2 and len(set(brk_list)) == 1) or (brk_list and all(x.isdigit() and len(x) <= 3 for x in brk_list)):
                for t in toplar:
                    t["barkod"] = ""

            boyahane = str(okunan.get("boyahane", "Fason Boyahane")).strip() or "Fason Boyahane"
            kumas = str(okunan.get("kumas_cinsi", "")).strip()
            bkod = str(okunan.get("boyahane_renk_kodu", "")).strip()

            df_esl = _ws_df(ws_eslestirme, ESLESTIRME_KOLONLARI, "eslestirme")
            df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")

            rno, esl_var, oneri = "", False, False
            if not df_esl.empty and bkod:
                esl = df_esl[(df_esl["boyahane"].apply(lambda x: tr_kucuk(x) == tr_kucuk(boyahane))) & (df_esl["boyahane_kodu"].apply(lambda x: tr_kucuk(x) == tr_kucuk(bkod)))]
                if not esl.empty:
                    rno, esl_var = str(esl.iloc[0]["renk_no"]).strip(), True

            if not rno and (kumas or bkod):
                aday = _eslestir_kartela(f"{kumas} {bkod}", df_krt, max_aday=1)
                if aday and aday[0][0] >= 0.65:
                    rno, oneri = aday[0][1], True

            k_kal, k_rad, k_var = kumas, "", False
            if rno and not df_krt.empty:
                kr = df_krt[df_krt["renk_no"].astype(str).str.strip() == rno]
                if not kr.empty:
                    k_var = True
                    k_kal = str(kr.iloc[0].get("kalite_ad", "")).strip() or kumas
                    k_rad = str(kr.iloc[0].get("renk_adi", "")).strip()

            iid = uuid.uuid4().hex[:10]
            veri = {
                "tip": "fis_al", "boyahane": boyahane, "kumas": kumas, "b_kod": bkod, "renk_no": rno,
                "kartela_kalite": k_kal, "kartela_renk_adi": k_rad, "toplar": toplar,
                "ekleyen": f"Telegram ({msg.from_user.first_name or 'Emir'})", "kartela_var": k_var, "esl_var": esl_var, "akilli_oneri": oneri,
            }
            with _KILIT:
                _BEKLEYEN[iid] = veri

            ozet, m = _fis_onay_hazirla(iid, veri)
            bot.edit_message_text(ozet, chat_id=msg.chat.id, message_id=b.message_id, reply_markup=m)
        except Exception as e:
            bot.edit_message_text(f"❌ Fiş okuma hatası: `{e}`", chat_id=msg.chat.id, message_id=b.message_id)

    @bot.callback_query_handler(func=lambda call: True)
    def handle_cb(call):
        if call.from_user.id not in yetkili_idler:
            bot.answer_callback_query(call.id, "Yetkisiz.")
            return

        data, uid = call.data or "", call.from_user.id
        k_etiket = f"Telegram ({call.from_user.first_name or 'Emir'})"
        cid, mid = call.message.chat.id, call.message.message_id

        if data.startswith("gerial_"):
            bot.answer_callback_query(call.id, "Geri alınıyor...")
            bot.edit_message_text(_yedekten_geri_yukle(yid=data.split("_", 1)[1], uid=uid), chat_id=cid, message_id=mid)
            return

        if data.startswith("iptal_"):
            iid = data.split("_", 1)[1]
            with _KILIT:
                _BEKLEYEN.pop(iid, None)
                _ADIM_BEKLEYEN.pop(uid, None)
            bot.edit_message_text("❌ İşlem iptal edildi.", chat_id=cid, message_id=mid)
            bot.answer_callback_query(call.id, "İptal edildi.")
            return

        if data.startswith("eklerenk_"):
            _, sid, rno = data.split("_", 2)
            with _KILIT:
                v = _BEKLEYEN.pop(sid, None)
            if v:
                _, m, txt = _stok_ekle_hazirla(rno, rno, v["metreler"], v["durum"], v["raf_no"], v["tedarikci"], v["aciklama"])
                bot.edit_message_text(txt, chat_id=cid, message_id=mid, reply_markup=m)
            return

        if data.startswith("hatmus_"):
            _, sid, idx = data.split("_", 2)
            with _KILIT:
                v = _BEKLEYEN.pop(sid, None)
            if v:
                firma = v["adaylar"][int(idx)]
                _, m, txt = _hatali_satis_hazirla(firma, v["idler"], v["sat_mt"], v["ambar"], zorunlu_firma=firma)
                bot.edit_message_text(txt, chat_id=cid, message_id=mid, reply_markup=m)
            return

        if data.startswith("svkmus_"):
            _, sid, idx = data.split("_", 2)
            with _KILIT:
                v = _BEKLEYEN.pop(sid, None)
            if v:
                firma = v["adaylar"][int(idx)]
                _, m, txt = _sevkiyat_hazirla(firma, v["sorgu"], v["adet"], v["ambar"], v["zorunlu_rno"], firma, v["zorunlu_idler"])
                bot.edit_message_text(txt, chat_id=cid, message_id=mid, reply_markup=m)
            return

        if data.startswith("svksec_"):
            _, sid, rno = data.split("_", 2)
            with _KILIT:
                v = _BEKLEYEN.pop(sid, None)
            if v:
                _, m, txt = _sevkiyat_hazirla(v["firma"], rno, v["adet"], v["ambar"], rno, v["firma"])
                bot.edit_message_text(txt, chat_id=cid, message_id=mid, reply_markup=m)
            return

        if data.startswith("renksec_"):
            iid = data.split("_", 1)[1]
            with _KILIT:
                islem = _BEKLEYEN.get(iid)
            if not islem:
                return
            df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
            m = types.InlineKeyboardMarkup()
            for _, kr in df_krt[df_krt["renk_no"].astype(str).str.strip() != ""].head(18).iterrows():
                rn = str(kr["renk_no"]).strip()
                m.row(types.InlineKeyboardButton(f"{rn} • {kr.get('kalite_ad','')} {kr.get('renk_adi','')}".strip()[:48], callback_data=f"secili_{iid}_{rn}"))
            m.row(types.InlineKeyboardButton("➕ Yeni Kartela Aç", callback_data=f"yenirenk_{iid}"), types.InlineKeyboardButton("❌ İptal", callback_data=f"iptal_{iid}"))
            bot.edit_message_text("🎨 Kartela rengi seçin:", chat_id=cid, message_id=mid, reply_markup=m)
            return

        if data.startswith("secili_"):
            _, iid, rno = data.split("_", 2)
            with _KILIT:
                islem = _BEKLEYEN.get(iid)
            if islem:
                df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
                kr = df_krt[df_krt["renk_no"].astype(str).str.strip() == rno]
                islem.update({"renk_no": rno, "kartela_var": not kr.empty, "esl_var": False, "akilli_oneri": False})
                if not kr.empty:
                    islem["kartela_kalite"] = str(kr.iloc[0].get("kalite_ad", "")).strip() or islem.get("kumas", "")
                    islem["kartela_renk_adi"] = str(kr.iloc[0].get("renk_adi", "")).strip()
                ozet, m = _fis_onay_hazirla(iid, islem)
                bot.edit_message_text(ozet, chat_id=cid, message_id=mid, reply_markup=m)
            return

        if data.startswith("yenirenk_"):
            iid = data.split("_", 1)[1]
            with _KILIT:
                islem = _BEKLEYEN.get(iid)
                if islem:
                    _ADIM_BEKLEYEN[uid] = {"iid": iid}
            if islem:
                bot.send_message(cid, f"➕ Format: `Renk No | Kalite Adı | Renk Adı` (Örn: `5321 | {_buyuk(islem.get('kumas') or 'SÜPER TAFTA')} | SİYAH`)")
            return

        if data.startswith("onay_"):
            iid = data.split("_", 1)[1]
            with _KILIT:
                islem = _BEKLEYEN.pop(iid, None)
            if not islem:
                bot.answer_callback_query(call.id, "İşlem süresi dolmuş.")
                return

            bot.answer_callback_query(call.id, "Kaydediliyor...")
            tip = islem["tip"]

            try:
                if tip == "fis_al":
                    rno, kad, rad = _buyuk(islem["renk_no"]), _buyuk(islem.get("kartela_kalite") or islem.get("kumas", "")), _buyuk(islem.get("kartela_renk_adi", ""))
                    toplar_baslik_kontrol()
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    yid = _yedek_al(uid, f"Fiş Girişi ({rno}: {len(islem['toplar'])} Top)", ["toplar", "kartela", "eslestirme"])

                    if not islem["kartela_var"]:
                        ws_kartela.append_row([metin_hucre_temizle(rno), metin_hucre_temizle(kad), metin_hucre_temizle(rad), ""], value_input_option="USER_ENTERED")
                    if not islem["esl_var"] and islem.get("b_kod"):
                        ws_eslestirme.append_row([islem["boyahane"], islem["b_kod"], rno], value_input_option="USER_ENTERED")

                    df_t = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=True)
                    son_id = int(pd.to_numeric(df_t["id"], errors="coerce").max()) if not df_t.empty else 0
                    zaman, satirlar, t_mt = _damga(), [], 0.0
                    for t in islem["toplar"]:
                        mt = sayi_temizle(t.get("metre", 0))
                        if mt > 0:
                            son_id += 1
                            t_mt += mt
                            satirlar.append([son_id, rno, islem["boyahane"], islem["b_kod"], tr_sayi_yaz(mt), tr_sayi_yaz(sayi_temizle(t.get("kg", 0))), "Depoda", barkod_temizle(t.get("barkod", "")), islem["ekleyen"], zaman, "", ""])
                    ws_toplar.append_rows(satirlar, value_input_option="USER_ENTERED")
                    _cache_temizle()
                    bot.edit_message_text(f"✅ *Stoğa Kaydedildi:* `{rno}` — *{len(satirlar)} Top* ({t_mt:.2f} mt)", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "manuel_stok_ekle":
                    toplar_baslik_kontrol()
                    yid = _yedek_al(uid, f"Manuel Giriş ({islem['renk_no']}: {len(islem['metreler'])} Top)", ["toplar"])
                    df_t = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=True)
                    son_id = int(pd.to_numeric(df_t["id"], errors="coerce").max()) if not df_t.empty else 0
                    zaman, tarih, satirlar = _damga(), _simdi().strftime("%d.%m.%Y"), []
                    for mt in islem["metreler"]:
                        son_id += 1
                        satirlar.append([son_id, islem["renk_no"], islem["tedarikci"], "-", tr_sayi_yaz(mt), tr_sayi_yaz(0.0), islem["durum"], "", k_etiket, zaman, metin_hucre_temizle(islem["raf_no"]), f"[{tarih} {islem['aciklama'] or 'Telegram Giriş'}]"])
                    ws_toplar.append_rows(satirlar, value_input_option="USER_ENTERED")
                    _cache_temizle("toplar")
                    bot.edit_message_text(f"✅ *Stoğa Eklendi:* `{islem['renk_no']}` — *{len(satirlar)} Top* ({sum(islem['metreler']):,.2f} mt)", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "excel_sayim":
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    toplar_baslik_kontrol()
                    yid = _yedek_al(uid, f"Excel Sayım ({islem['dosya']}: {len(islem['satirlar'])} Top)", ["toplar", "kartela"])
                    df_t = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=True)
                    son_id = int(pd.to_numeric(df_t["id"], errors="coerce").max()) if not df_t.empty else 0
                    zaman, tarih = _damga(), _simdi().strftime("%d.%m.%Y")
                    satirlar = []
                    for s in islem["satirlar"]:
                        son_id += 1
                        satirlar.append([son_id, s["renk_no"], "Toplu Sayım", "-", tr_sayi_yaz(s["metre"]), tr_sayi_yaz(s["kg"]), s["durum"], "", k_etiket, zaman, metin_hucre_temizle(s["raf_no"]), f"[{tarih} Excel Sayım]"])
                    if islem["yeni_krt"]:
                        ws_kartela.append_rows(islem["yeni_krt"], value_input_option="USER_ENTERED")
                    ws_toplar.append_rows(satirlar, value_input_option="USER_ENTERED")
                    _cache_temizle()
                    bot.edit_message_text(f"✅ *Toplu Sayım Aktarıldı:* *{len(satirlar)} Top* ({islem['top_mt']:,.2f} mt)", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "iade_ekle":
                    toplar_baslik_kontrol()
                    sevkiyat_baslik_kontrol()
                    yid = _yedek_al(uid, f"İade Girişi ({islem['renk_no']}: {len(islem['metreler'])} Top)", ["toplar", "sevkiyat"])
                    df_t = _ws_df(ws_toplar, TOPLAR_KOLONLARI, "toplar", taze=True)
                    df_s = _ws_df(ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat", taze=True)
                    son_id = int(pd.to_numeric(df_t["id"], errors="coerce").max()) if not df_t.empty else 0
                    son_sid = int(pd.to_numeric(df_s["id"], errors="coerce").max()) if not df_s.empty else 0
                    simdi = _simdi()
                    zaman, tarih = simdi.strftime("%d.%m.%Y %H:%M"), simdi.strftime("%d.%m.%Y")
                    ifis = f"IADE-{simdi.strftime('%Y%m%d')}-{son_sid + 1}"
                    t_rows, s_rows = [], []
                    for mt in islem["metreler"]:
                        son_id += 1
                        t_rows.append([son_id, islem["renk_no"], f"İade ({islem['firma']})" if islem["firma"] else "İade", "-", tr_sayi_yaz(mt), tr_sayi_yaz(0.0), islem["durum"], "", k_etiket, zaman, metin_hucre_temizle(islem["raf_no"]), f"[{tarih} İade - {ifis}]"])
                        if islem["firma"]:
                            son_sid += 1
                            s_rows.append([son_sid, ifis, tarih, islem["firma"], islem["renk_no"], tr_sayi_yaz(-mt), tr_sayi_yaz(0.0), son_id, k_etiket, zaman])
                    ws_toplar.append_rows(t_rows, value_input_option="USER_ENTERED")
                    if s_rows:
                        ws_sevkiyat.append_rows(s_rows, value_input_option="USER_ENTERED")
                    _cache_temizle()
                    bot.edit_message_text(f"✅ *İade Kaydedildi:* `{islem['renk_no']}` — *{len(t_rows)} Top* ({sum(islem['metreler']):.2f} mt)", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "top_guncelle":
                    yid = _yedek_al(uid, f"Top Güncelleme ({islem['aksiyon']}: {', '.join(islem['idler'])})", ["toplar"])
                    hedef = set(islem["idler"])
                    aks, d_mt, raf, ack = islem["aksiyon"], islem["dus_mt"], _buyuk(islem["raf_no"]), islem["aciklama"]
                    tarih = _simdi().strftime("%d.%m.%Y")

                    def _fn(r, idx):
                        tid = str(r[idx["id"]]).strip()
                        if tid not in hedef:
                            return None
                        mt, kg = sayi_temizle(r[idx["metre"]]), sayi_temizle(r[idx["kg"]])
                        enot = str(r[idx["konum_notu"]]).strip()
                        if aks == "numune_dus":
                            kalan = round(max(0.0, mt - d_mt), 2)
                            r[idx["metre"]] = tr_sayi_yaz(kalan)
                            r[idx["kg"]] = tr_sayi_yaz(round(kg * (kalan / mt), 2) if mt > 0 else 0.0)
                            if kalan <= 0.01:
                                r[idx["durum"]] = "Sevk Edildi"
                            r[idx["konum_notu"]] = f"{enot} | [{tarih} Fire -{d_mt:.2f}m: {ack}]".strip(" |")
                            return f"Top `#{tid}`: {mt:.2f}m → *{kalan:.2f}m*"
                        if aks == "hatali_ayir":
                            r[idx["durum"]] = "Hatalı"
                            if raf:
                                r[idx["raf_no"]] = metin_hucre_temizle(raf)
                            r[idx["konum_notu"]] = f"{enot} | [{tarih} Hatalı: {ack}]".strip(" |")
                            return f"Top `#{tid}` → Hatalı Havuzu"
                        if aks == "saglam_al":
                            r[idx["durum"]] = "Depoda"
                            r[idx["konum_notu"]] = f"{enot} | [{tarih} Sağlam]".strip(" |")
                            return f"Top `#{tid}` → Depoda"
                        if aks == "raf_guncelle":
                            r[idx["raf_no"]] = metin_hucre_temizle(raf)
                            return f"Top `#{tid}` → Raf *{raf}*"
                        return None

                    sonuclar = _toplar_satir_guncelle(_fn)
                    bot.edit_message_text("✅ *Güncellendi:*\n" + "\n".join(f"• {s}" for s in sonuclar), chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "musteri_ekle":
                    kolonlari_tamamla(ws_musteriler, MUSTERI_KOLONLARI)
                    yid = _yedek_al(uid, f"Yeni Cari ({islem['firma']})", ["musteriler"])
                    ws_musteriler.append_row([metin_hucre_temizle(islem["firma"]), metin_hucre_temizle(islem["tel"]), metin_hucre_temizle(islem["mail"]), metin_hucre_temizle(islem["adres"])], value_input_option="USER_ENTERED")
                    _cache_temizle("musteriler")
                    bot.edit_message_text(f"✅ *Cari Eklendi:* *{islem['firma']}*", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "kartela_ekle":
                    kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                    yid = _yedek_al(uid, f"Yeni Kartela ({islem['renk_no']})", ["kartela"])
                    ws_kartela.append_row([metin_hucre_temizle(islem["renk_no"]), metin_hucre_temizle(islem["kalite_ad"]), metin_hucre_temizle(islem["renk_adi"]), ""], value_input_option="USER_ENTERED")
                    _cache_temizle("kartela")
                    bot.edit_message_text(f"✅ *Kartela Eklendi:* `{islem['renk_no']}` — *{islem['kalite_ad']} {islem['renk_adi']}*", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip == "sevkiyat_iptal":
                    yid = _yedek_al(uid, f"Fiş İptali ({islem['fis_no']})", ["toplar", "sevkiyat"])
                    svk = ws_sevkiyat.get_all_values()
                    baslik = svk[0]
                    ifis = baslik.index("fis_no") if "fis_no" in baslik else 1
                    itop = baslik.index("top_id") if "top_id" in baslik else 7
                    kalan, geri_idler = [baslik], set()
                    for r in svk[1:]:
                        if len(r) > ifis and str(r[ifis]).strip().upper() == islem["fis_no"]:
                            if len(r) > itop:
                                geri_idler.add(str(r[itop]).strip())
                        else:
                            kalan.append(r)
                    ws_sevkiyat.clear()
                    ws_sevkiyat.update("A1", kalan, value_input_option="USER_ENTERED")
                    if geri_idler:
                        _toplar_satir_guncelle(lambda r, idx: r.__setitem__(idx["durum"], "Depoda") or "ok" if str(r[idx["id"]]).strip() in geri_idler else None)
                    _cache_temizle()
                    bot.edit_message_text(f"✅ *Fiş İptal Edildi:* `{islem['fis_no']}` ({len(geri_idler)} top depoya döndü)", chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid))

                elif tip in ("sevkiyat", "hatali_satis"):
                    sevkiyat_baslik_kontrol()
                    yid = _yedek_al(uid, f"Sevkiyat ({islem['firma']} - {islem['fis_no']})", ["toplar", "sevkiyat"])
                    simdi = _simdi()
                    tarih, zaman = simdi.strftime("%d.%m.%Y"), simdi.strftime("%d.%m.%Y %H:%M")

                    if tip == "sevkiyat":
                        hedef_idler = {str(s["id"]).strip() for s in islem["satirlar"]}
                        _toplar_satir_guncelle(lambda r, idx: r.__setitem__(idx["durum"], "Sevk Edildi") or "ok" if str(r[idx["id"]]).strip() in hedef_idler else None)
                        kalem_list = [
                            {"id": str(s["id"]).strip(), "renk_no": str(s["renk_no"]), "kalite_ad": str(s["kalite_ad"]), "renk_adi": str(s["renk_adi"]), "barkod": barkod_temizle(s.get("barkod", "")), "sevk_mt": float(s["metre_num"]), "sevk_kg": float(s["kg_num"])}
                            for s in islem["satirlar"]
                        ]
                    else:
                        kmap = {str(k["id"]).strip(): k for k in islem["kalemler"]}
                        def _hat_fn(r, idx):
                            tid = str(r[idx["id"]]).strip()
                            if tid not in kmap:
                                return None
                            kb = kmap[tid]
                            enot = str(r[idx["konum_notu"]]).strip()
                            if kb["tamami"]:
                                r[idx["durum"]] = "Sevk Edildi"
                                r[idx["konum_notu"]] = f"{enot} | [{tarih} Hatalı Sevk: {islem['firma']}]".strip(" |")
                            else:
                                r[idx["metre"]] = tr_sayi_yaz(kb["kalan_mt"])
                                r[idx["kg"]] = tr_sayi_yaz(kb["kalan_kg"])
                                r[idx["konum_notu"]] = f"{enot} | [{tarih} Hatalı Kesim -{kb['sevk_mt']:.2f}m]".strip(" |")
                            return "ok"
                        _toplar_satir_guncelle(_hat_fn)
                        kalem_list = islem["kalemler"]

                    df_s = _ws_df(ws_sevkiyat, SEVKIYAT_KOLONLARI, "sevkiyat", taze=True)
                    son_sid = int(pd.to_numeric(df_s["id"], errors="coerce").max()) if not df_s.empty else 0
                    svk_rows, pdf_rows = [], []
                    for k in kalem_list:
                        son_sid += 1
                        svk_rows.append([son_sid, islem["fis_no"], tarih, islem["firma"], k["renk_no"], tr_sayi_yaz(k["sevk_mt"]), tr_sayi_yaz(k["sevk_kg"]), int(k["id"]) if k["id"].isdigit() else k["id"], k_etiket, zaman])
                        pdf_rows.append({
                            "Barkod": k["barkod"],
                            "Kalite Adı": f"{k['kalite_ad']} (2. Kalite)" if tip == "hatali_satis" else k["kalite_ad"],
                            "Renk No": k["renk_no"],
                            "Renk Adı": k["renk_adi"],
                            "Metre (mt)": k["sevk_mt"],
                            "Kilo (kg)": k["sevk_kg"],
                        })
                    ws_sevkiyat.append_rows(svk_rows, value_input_option="USER_ENTERED")
                    _cache_temizle()

                    ceki_df = pd.DataFrame(pdf_rows)
                    pdf = pdf_olustur(ceki_df, islem["fis_no"], islem["firma"], tarih)
                    temiz_f = "".join(c if c.isalnum() or c in (" ", "-", "_") else "_" for c in islem["firma"]).strip()
                    dad = f"Ceki_Listesi_{islem['fis_no']}_{temiz_f}.pdf"
                    t_mt, t_kg = float(ceki_df["Metre (mt)"].sum()), float(ceki_df["Kilo (kg)"].sum())

                    _, mail_not = ceki_listesi_otomatik_mail_gonder(islem["eposta"], islem["firma"], islem["fis_no"], tarih, len(ceki_df), t_mt, t_kg, pdf, dad, islem["ambar"])
                    bot.edit_message_text(
                        f"✅ *Sevkiyat Tamamlandı*\n• *Müşteri:* {islem['firma']} | *Fiş:* `{islem['fis_no']}`\n• *Miktar:* *{len(ceki_df)} Top* • *{t_mt:.2f} mt*\n• *E-Posta:* {mail_not}",
                        chat_id=cid, message_id=mid, reply_markup=_geri_al_markup(yid),
                    )
                    bot.send_document(cid, document=(dad, pdf), caption=f"📄 {islem['firma']} — Çeki Listesi (`{islem['fis_no']}`)")

            except Exception as e:
                bot.edit_message_text(f"❌ İşlem hatası: `{e}`", chat_id=cid, message_id=mid)

    @bot.message_handler(func=lambda m: True, content_types=["text"])
    def handle_text(msg):
        if not yetkili(msg):
            return
        metin = (msg.text or "").strip()
        if not metin:
            return

        uid, nm = msg.from_user.id, _norm(metin)
        k_adi = f"Telegram ({msg.from_user.first_name or 'Emir'})"

        if nm in ("yenile", "tazele", "verileri yenile"):
            _cache_temizle()
            bot.reply_to(msg, "🔄 Önbellek sıfırlandı.")
            return

        if nm in ("geri al", "son islemi geri al", "yanlis oldu geri al"):
            bot.reply_to(msg, _sayim_geri_al(uid) or _yedekten_geri_yukle(uid=uid))
            return

        if nm.startswith(("sayim ac", "sayim baslat")):
            icerik = re.sub(r"^(sayım\s*aç|sayim\s*ac|sayım\s*başlat|sayim\s*baslat)\s*:?\s*", "", metin, flags=re.IGNORECASE).strip()
            if "|" in icerik:
                p = [x.strip() for x in icerik.split("|")]
                bot.reply_to(msg, _sayim_baslat(uid, p[0], p[1] if len(p) > 1 else "", p[2] if len(p) > 2 else "", raf_no=p[3] if len(p) > 3 else ""))
                return

        with _KILIT:
            ot = _SAYIM_OTURUM.get(uid)
        if ot:
            if nm in ("sayim kapat", "sayimi kapat", "bitir", "tamamla"):
                with _KILIT:
                    _SAYIM_OTURUM.pop(uid, None)
                bot.reply_to(msg, f"🔴 *Sayım Kapatıldı:* *{ot['toplam_top']} Top* • *{ot['toplam_mt']:,.2f} mt*")
                return
            if nm.startswith("raf "):
                with _KILIT:
                    ot["raf_no"] = _buyuk(metin.split(" ", 1)[1])
                bot.reply_to(msg, f"📍 Raf güncellendi: *{ot['raf_no']}*")
                return
            if nm.startswith("renk "):
                bot.reply_to(msg, _sayim_baslat(uid, sorgu=metin.split(" ", 1)[1].strip(), raf_no=ot.get("raf_no", ""), durum=ot.get("durum", "Depoda")))
                return
            mt_list = _metre_listesi_cikar(metin)
            if mt_list:
                res, m = _sayim_parti_ekle(uid, mt_list, k_adi)
                bot.reply_to(msg, res, reply_markup=m)
                return

        with _KILIT:
            adim = _ADIM_BEKLEYEN.get(uid)
        if adim:
            p = [x.strip() for x in metin.split("|")]
            if len(p) < 2 or not p[0] or not p[1]:
                bot.reply_to(msg, "⚠️ Format: `Renk No | Kalite Adı | Renk Adı`")
                return
            with _KILIT:
                _ADIM_BEKLEYEN.pop(uid, None)
                islem = _BEKLEYEN.get(adim["iid"])
            if islem:
                rno, kad, rad = _buyuk(p[0]), _buyuk(p[1]), _buyuk(p[2]) if len(p) >= 3 else ""
                df_krt = _ws_df(ws_kartela, KARTELA_KOLONLARI, "kartela")
                islem.update({"renk_no": rno, "kartela_kalite": kad, "kartela_renk_adi": rad, "kartela_var": (not df_krt.empty and rno in df_krt["renk_no"].astype(str).str.strip().apply(_buyuk).values), "esl_var": False, "akilli_oneri": False})
                ozet, m = _fis_onay_hazirla(adim["iid"], islem)
                bot.send_message(msg.chat.id, ozet, reply_markup=m)
            return

        b = bot.reply_to(msg, "⏳ İşleniyor...")
        try:
            cozum, hata = _ai_komut_coz(uid, metin=metin)
            if hata or not cozum:
                _mesaj_gonder(bot, msg.chat.id, b.message_id, _stok_ozeti(metin))
                return
            _ai_yanit_uygula(msg, b, cozum)
        except Exception as e:
            bot.edit_message_text(f"❌ Hata: `{e}`", chat_id=msg.chat.id, message_id=b.message_id)

    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25, skip_pending=True)
        except Exception:
            time.sleep(5)


@st.cache_resource
def telegram_botunu_baslat():
    token = _secrets_den_deger_bul(["TELEGRAM_BOT_TOKEN", "bot_token", "telegram_token"])
    ham = _secrets_den_deger_bul(["TELEGRAM_YETKILI_IDLER", "yetkili_idler", "allowed_ids"])
    yetkililer = {int(p.strip()) for p in ham.replace(";", ",").split(",") if p.strip().lstrip("-").isdigit()}
    if not token or not yetkililer:
        return False

    threading.Thread(target=_bot_calistir, args=(token, yetkililer), daemon=True, name="HaccarTelegramBot").start()
    return True
