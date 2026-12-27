import pandas as pd
from datetime import datetime
import difflib
import re


def simdi_damga():
    return datetime.now().strftime("%d.%m.%Y %H:%M")


def sayi_temizle(val):
    try:
        if pd.isna(val) or str(val).strip() == "":
            return 0.0
        if isinstance(val, (int, float)):
            return round(float(val), 2)
        s = str(val).strip()
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        elif "," in s:
            s = s.replace(",", ".")
        return round(float(s), 2)
    except Exception:
        return 0.0


def tr_sayi_yaz(val):
    return f"{sayi_temizle(val):.2f}".replace(".", ",")


def tr_kucuk(metin):
    return str(metin).replace("İ", "i").replace("I", "ı").lower()


def metin_hucre_temizle(val):
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    if s.lower() in ("nan", "none", "nat"):
        return ""
    if s.endswith(".0") and s[:-2].replace(" ", "").isdigit():
        s = s[:-2]
    return s


def barkod_temizle(val):
    return metin_hucre_temizle(val).replace(" ", "").upper()


def ocr_sayi_duzelt(val, max_makul=250.0):
    num = sayi_temizle(val)
    if num >= max_makul:
        num = round(num / 100.0, 2)
    return num


def telefon_son10_temizle(tel):
    rakamlar = re.sub(r"\D", "", str(tel or ""))
    if rakamlar.startswith("0090") and len(rakamlar) >= 14:
        rakamlar = rakamlar[4:]
    elif rakamlar.startswith("90") and len(rakamlar) == 12:
        rakamlar = rakamlar[2:]
    elif rakamlar.startswith("0") and len(rakamlar) == 11:
        rakamlar = rakamlar[1:]
    return rakamlar


def telefon_whatsapp_formatla(tel):
    if not tel or pd.isna(tel):
        return ""
    rakamlar = re.sub(r"\D", "", str(tel))
    if not rakamlar:
        return ""
    if rakamlar.startswith("00"):
        rakamlar = rakamlar[2:]
    elif rakamlar.startswith("0") and len(rakamlar) == 11:
        rakamlar = "90" + rakamlar[1:]
    elif len(rakamlar) == 10 and rakamlar.startswith("5"):
        rakamlar = "90" + rakamlar
    return rakamlar


def tr_gsm_gecerli_mi(tel):
    ham_rakam = re.sub(r"\D", "", str(tel or ""))
    if len(ham_rakam) < 10:
        return False, "Lütfen en az 10 haneli geçerli bir telefon numarası girin (Örn: 0532 XXX XX XX)."

    temiz_str = str(tel or "").strip()
    if (temiz_str.startswith("+") and not temiz_str.startswith("+90")) or (ham_rakam.startswith("00") and not ham_rakam.startswith("0090")):
        if 10 <= len(ham_rakam) <= 15 and len(set(ham_rakam[-8:])) >= 3:
            return True, ""
        return False, "Lütfen geçerli bir uluslararası telefon numarası girin."

    son10 = telefon_son10_temizle(tel)
    if len(son10) != 10:
        return False, "Telefon numarası 10 veya 11 haneli olmalıdır (Örn: 0532 123 45 67)."

    if not (son10.startswith(("50", "51", "52", "53", "54", "55", "56")) or son10[0] in ("2", "3", "4")):
        return False, "Lütfen geçerli bir Türkiye GSM (05XX) veya sabit iş telefonu numarası girin."

    son7 = son10[3:]
    if len(set(son7)) <= 2 or son7 in ("1234567", "2345678", "3456789", "7654321", "9876543", "0000000", "1111111"):
        return False, "Lütfen gerçek ve aktif kullanılan bir telefon numarası girin."

    return True, ""


def firma_cekirdek_normalize(ad):
    s = tr_kucuk(str(ad or "").strip())
    s = re.sub(r"[^\w\sçğıöşü]", " ", s)
    ekler = {
        "tekstil", "sanayi", "san", "ticaret", "tic", "limited", "ltd", "sirketi", "şirketi",
        "sti", "şti", "anonim", "as", "aş", "konfeksiyon", "giyim", "kumas", "kumaş",
        "dokuma", "ipek", "moda", "triko", "ic", "iç", "dis", "dış", "pazarlama", "paz",
        "ithalat", "ihracat", "ve", "grup", "group", "holding", "insaat", "inşaat", "orgu", "örgü"
    }
    kelimeler = [k for k in s.split() if k not in ekler and len(k) > 1]
    return " ".join(kelimeler) if kelimeler else " ".join(s.split())


def akilli_firma_benzerlik_skoru(girilen_firma, kayit_firma):
    hedef_tam = tr_kucuk(str(girilen_firma or "").strip())
    kayit_tam = tr_kucuk(str(kayit_firma or "").strip())
    hedef_cek = firma_cekirdek_normalize(girilen_firma)
    kayit_cek = firma_cekirdek_normalize(kayit_firma)

    if not hedef_tam or not kayit_tam:
        return 0.0
    if hedef_tam == kayit_tam or (hedef_cek and hedef_cek == kayit_cek):
        return 1.0

    skorlar = [difflib.SequenceMatcher(None, hedef_tam, kayit_tam).ratio()]
    if hedef_cek and kayit_cek:
        skorlar.append(difflib.SequenceMatcher(None, hedef_cek, kayit_cek).ratio())
        if len(hedef_cek) >= 4 and len(kayit_cek) >= 4:
            if hedef_cek in kayit_cek or kayit_cek in hedef_cek:
                skorlar.append(0.88)
        h_set = set(hedef_cek.split())
        k_set = set(kayit_cek.split())
        if h_set and k_set and (h_set & k_set):
            ortak_oran = len(h_set & k_set) / min(len(h_set), len(k_set))
            if ortak_oran >= 0.5:
                skorlar.append(0.84)

    return max(skorlar)


def akilli_cari_dogrula(df_musteriler, girilen_firma, girilen_tel):
    if df_musteriler.empty:
        return False, "", "", "Sistemde kayıtlı müşteri listesi bulunamadı."

    hedef_tel10 = telefon_son10_temizle(girilen_tel)
    if len(hedef_tel10) < 10:
        return False, "", "", "Geçerli bir 10 haneli telefon numarası girilmelidir."

    en_iyi_cari = ""
    en_iyi_skor = 0.0
    en_iyi_sifre = ""
    tel_bulundu_ama_firma_uyumsuz = False

    for _, r in df_musteriler.iterrows():
        kayit_firma = metin_hucre_temizle(r.get("firma_adi", ""))
        kayit_tel10 = telefon_son10_temizle(r.get("telefon", ""))
        if not kayit_firma or len(kayit_tel10) < 10:
            continue

        if hedef_tel10 == kayit_tel10:
            benzerlik = akilli_firma_benzerlik_skoru(girilen_firma, kayit_firma)
            if benzerlik >= 0.65:
                if benzerlik > en_iyi_skor:
                    en_iyi_skor = benzerlik
                    en_iyi_cari = kayit_firma
                    en_iyi_sifre = metin_hucre_temizle(r.get("portal_sifre", ""))
            else:
                tel_bulundu_ama_firma_uyumsuz = True

    if en_iyi_cari:
        return True, en_iyi_cari, en_iyi_sifre, f"Tel + Firma Eşleşti (%{int(en_iyi_skor * 100)})"

    if tel_bulundu_ama_firma_uyumsuz:
        return False, "", "", "Girdiğiniz telefon numarası ile şirket ismi birbirini tutmuyor! Lütfen sistemde kayıtlı şirket adınızı girin."

    return False, "", "", "Girdiğiniz telefon numarası ve şirket ismi sistemdeki kayıtlarımızla uyuşmuyor. Erişim reddedildi."


def sonraki_fis_no_getir(df_sevkiyat):
    en_yuksek = 1000
    if not df_sevkiyat.empty and "fis_no" in df_sevkiyat.columns:
        for val in df_sevkiyat["fis_no"].dropna().astype(str):
            temiz = val.strip()
            if temiz.isdigit():
                num = int(temiz)
                if num > en_yuksek:
                    en_yuksek = num
    return str(en_yuksek + 1)


def mukerrer_fis_kontrol(df_toplar_mevcut, kontrol_edilecek_df, boyahane_adi="", boyahane_kodu=""):
    kayitli_barkod_bilgi = {}
    if not df_toplar_mevcut.empty and "barkod" in df_toplar_mevcut.columns:
        for _, r in df_toplar_mevcut.iterrows():
            b = barkod_temizle(r.get("barkod", ""))
            if b:
                kayitli_barkod_bilgi[b] = {
                    "id": metin_hucre_temizle(r.get("id", "")),
                    "durum": metin_hucre_temizle(r.get("durum", "Depoda")),
                    "ekleyen": metin_hucre_temizle(r.get("ekleyen", "")),
                    "metre": sayi_temizle(r.get("metre", 0)),
                }

    sistemde_var = []
    tablo_ici_tekrar = []
    gorulen_bu_tabloda = set()

    for _, r in kontrol_edilecek_df.iterrows():
        mt = sayi_temizle(r.get("metre", 0))
        if mt <= 0:
            continue
        b = barkod_temizle(r.get("barkod", ""))
        if not b:
            continue
        if b in gorulen_bu_tabloda and b not in tablo_ici_tekrar:
            tablo_ici_tekrar.append(b)
        gorulen_bu_tabloda.add(b)

        if b in kayitli_barkod_bilgi and not any(x["barkod"] == b for x in sistemde_var):
            bilgi = kayitli_barkod_bilgi[b]
            sistemde_var.append({
                "barkod": b,
                "id": bilgi["id"],
                "durum": bilgi["durum"],
                "ekleyen": bilgi["ekleyen"],
                "metre": bilgi["metre"],
            })

    barkodsuz_ayni_fis = False
    yeni_mt_listesi = sorted([
        round(sayi_temizle(r.get("metre", 0)), 2)
        for _, r in kontrol_edilecek_df.iterrows()
        if sayi_temizle(r.get("metre", 0)) > 0
    ])
    if len(yeni_mt_listesi) >= 2 and not sistemde_var and not df_toplar_mevcut.empty:
        b_hedef = tr_kucuk(boyahane_adi.strip())
        k_hedef = tr_kucuk(boyahane_kodu.strip())
        if b_hedef and k_hedef:
            ayni_parti = df_toplar_mevcut[
                (df_toplar_mevcut["boyahane"].apply(lambda x: tr_kucuk(str(x).strip())) == b_hedef) &
                (df_toplar_mevcut["boyahane_kodu"].apply(lambda x: tr_kucuk(str(x).strip())) == k_hedef)
            ]
            if len(ayni_parti) == len(yeni_mt_listesi):
                mevcut_mt_listesi = sorted([round(sayi_temizle(x), 2) for x in ayni_parti["metre"].tolist()])
                if mevcut_mt_listesi == yeni_mt_listesi:
                    barkodsuz_ayni_fis = True

    return sistemde_var, tablo_ici_tekrar, barkodsuz_ayni_fis


def musteri_telefon_bul(df_musteriler, firma_adi):
    if df_musteriler.empty or not firma_adi:
        return ""
    hedef = str(firma_adi).strip().lower()
    eslesen = df_musteriler[df_musteriler["firma_adi"].astype(str).str.strip().str.lower() == hedef]
    if not eslesen.empty and "telefon" in eslesen.columns:
        return str(eslesen.iloc[0]["telefon"]).strip()
    return ""


def musteri_tam_adres_bul(df_musteriler, firma_adi):
    if df_musteriler.empty or not firma_adi:
        return "", ""
    hedef = tr_kucuk(str(firma_adi).strip())
    eslesen = df_musteriler[df_musteriler["firma_adi"].apply(lambda x: tr_kucuk(str(x).strip())) == hedef]
    if eslesen.empty:
        return "", ""
    r = eslesen.iloc[0]
    adres = metin_hucre_temizle(r.get("adres", ""))
    ilce = metin_hucre_temizle(r.get("ilce", ""))
    il = metin_hucre_temizle(r.get("il", ""))
    tel = metin_hucre_temizle(r.get("telefon", ""))
    sehir_parca = " / ".join([p for p in [ilce, il] if p])
    tam_adres = f"{adres}\n{sehir_parca}".strip() if (adres and sehir_parca) else (adres or sehir_parca)
    return tam_adres, tel


def musteri_excel_ayristir(yuklenen_df):
    if yuklenen_df.empty:
        return []
    basliklar = {"müşteri ve tedarikçi ismi", "müşteri adı", "firma adı", "ünvan", "unvan"}
    kayitlar = []
    for idx, row in yuklenen_df.iterrows():
        firma = metin_hucre_temizle(row.iloc[0]) if len(row) > 0 else ""
        if not firma or (idx == 0 and tr_kucuk(firma) in basliklar):
            continue
        kayitlar.append({
            "firma_adi": firma,
            "telefon": metin_hucre_temizle(row.iloc[5]) if len(row) > 5 else "",
            "eposta": metin_hucre_temizle(row.iloc[1]) if len(row) > 1 else "",
            "adres": metin_hucre_temizle(row.iloc[2]) if len(row) > 2 else "",
            "il": metin_hucre_temizle(row.iloc[3]) if len(row) > 3 else "",
            "ilce": metin_hucre_temizle(row.iloc[4]) if len(row) > 4 else "",
            "vergi_dairesi": metin_hucre_temizle(row.iloc[7]) if len(row) > 7 else "",
            "vergi_no": metin_hucre_temizle(row.iloc[8]) if len(row) > 8 else "",
            "not": "",
            "portal_sifre": ""
        })
    return kayitlar
