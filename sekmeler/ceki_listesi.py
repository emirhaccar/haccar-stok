import streamlit as st
import pandas as pd
from datetime import datetime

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


def _iade_fisi_mi(fis_no):
    s = tr_kucuk(str(fis_no or "").strip())
    return s.startswith("iade-") or s.startswith("iade_")


def _sonraki_iade_fis_no_getir(df_sevkiyat):
    bugun_str = datetime.now().strftime("%Y%m%d")
    on_ek = f"IADE-{bugun_str}-"
    max_sira = 0
    if df_sevkiyat is not None and not df_sevkiyat.empty and "fis_no" in df_sevkiyat.columns:
        for fn in df_sevkiyat["fis_no"].dropna().astype(str):
            fn_temiz = fn.strip().upper()
            if fn_temiz.startswith(on_ek):
                kalan = fn_temiz[len(on_ek):]
                if kalan.isdigit():
                    max_sira = max(max_sira, int(kalan))
    return f"{on_ek}{max_sira + 1:03d}"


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


def iade_fisi_iptal_et(hedef_fis_no):
    tum_svk = ws_sevkiyat.get_all_values()
    if len(tum_svk) <= 1:
        return 0
    svk_baslik = tum_svk[0]
    fis_idx = svk_baslik.index("fis_no") if "fis_no" in svk_baslik else 1
    top_id_idx = svk_baslik.index("top_id") if "top_id" in svk_baslik else -1

    silinecek, kalan = [], [svk_baslik]
    for row in tum_svk[1:]:
        if len(row) > fis_idx and str(row[fis_idx]).strip() == str(hedef_fis_no).strip():
            silinecek.append(row)
        else:
            kalan.append(row)
    if not silinecek:
        return 0

    silinecek_top_idler = {
        str(r[top_id_idx]).strip()
        for r in silinecek
        if top_id_idx != -1 and len(r) > top_id_idx and str(r[top_id_idx]).strip()
    }

    tum_toplar = ws_toplar.get_all_values()
    if len(tum_toplar) > 1 and silinecek_top_idler:
        top_baslik = tum_toplar[0]
        kalan_toplar = [top_baslik]
        for t_r in tum_toplar[1:]:
            tid = str(t_r[0]).strip() if t_r else ""
            if tid in silinecek_top_idler:
                if len(t_r) > 2 and "iade" in tr_kucuk(str(t_r[2])) and str(t_r[6]).strip() != "Sevk Edildi":
                    continue
                elif str(t_r[6]).strip() != "Sevk Edildi":
                    t_r[6] = "Sevk Edildi"
            kalan_toplar.append(t_r)
        ws_toplar.clear()
        ws_toplar.update("A1", kalan_toplar, value_input_option="USER_ENTERED")

    ws_sevkiyat.clear()
    ws_sevkiyat.update("A1", kalan, value_input_option="USER_ENTERED")
    return len(silinecek)


def sevk_gecmisinden_iade_kaydet(firma, fis_no, tarih_str, secilen_kalemler_df, aktif_kullanici):
    sevkiyat_baslik_kontrol()
    tum_toplar = ws_toplar.get_all_values()
    if tum_toplar:
        top_baslik = tum_toplar[0]
        for k in TOPLAR_KOLONLARI:
            if k not in top_baslik:
                top_baslik.append(k)
        top_satirlar = [r + [""] * (len(top_baslik) - len(r)) if len(r) < len(top_baslik) else r[:len(top_baslik)] for r in tum_toplar[1:]]
    else:
        top_baslik = TOPLAR_KOLONLARI.copy()
        top_satirlar = []

    idler = [int(r[0]) for r in top_satirlar if r and str(r[0]).strip().isdigit()]
    son_top_id = max(idler) if idler else 0

    tum_svk = ws_sevkiyat.get_all_values()
    svk_baslik = tum_svk[0] if tum_svk else SEVKIYAT_KOLONLARI.copy()
    for k in SEVKIYAT_KOLONLARI:
        if k not in svk_baslik:
            svk_baslik.append(k)
    svk_idler = [int(r[0]) for r in tum_svk[1:] if r and str(r[0]).strip().isdigit()]
    son_svk_id = max(svk_idler) if svk_idler else 0

    raf_idx = top_baslik.index("raf_no") if "raf_no" in top_baslik else -1
    konum_idx = top_baslik.index("konum_notu") if "konum_notu" in top_baslik else -1

    yeni_svk_satirlari = []
    zaman_damgasi = simdi_damga()
    bugun_barkod_prefix = datetime.now().strftime("%y%m%d")
    islenen_say = 0

    for _, row in secilen_kalemler_df.iterrows():
        eski_top_id = str(row.get("top_id", "")).strip()
        renk_no = str(row.get("Renk No", "")).strip()
        sevk_mt = sayi_temizle(row.get("Sevk Mt", 0))
        sevk_kg = sayi_temizle(row.get("Sevk Kg", 0))
        donen_mt = sayi_temizle(row.get("Dönen Mt", 0))
        havuz_secim = str(row.get("Durum", "Depo")).replace("▾", "").strip()
        havuz_durum = "Hatalı" if tr_kucuk(havuz_secim) == "hatalı" else "Depoda"
        raf_val = str(row.get("Raf No", "")).strip()
        not_val = str(row.get("İade Notu", "")).strip()

        if not renk_no or donen_mt <= 0:
            continue

        oran = (donen_mt / sevk_mt) if sevk_mt > 0 else 1.0
        donen_kg = round(sevk_kg * oran, 2) if sevk_kg > 0 else 0.0
        konum_metni = f"İade ({firma} - {fis_no.strip()})" + (f" | {not_val}" if not_val else "")

        hedef_kayit_top_id = ""
        eski_top_bulundu = False

        if eski_top_id:
            for t_r in top_satirlar:
                if str(t_r[0]).strip() == eski_top_id and str(t_r[6]).strip() == "Sevk Edildi":
                    if abs(sevk_mt - donen_mt) <= 0.20:
                        t_r[4] = tr_sayi_yaz(donen_mt)
                        t_r[5] = tr_sayi_yaz(donen_kg)
                        t_r[6] = havuz_durum
                        if raf_idx != -1 and raf_val:
                            t_r[raf_idx] = raf_val
                        if konum_idx != -1:
                            t_r[konum_idx] = konum_metni
                        hedef_kayit_top_id = eski_top_id
                        eski_top_bulundu = True
                    break

        if not eski_top_bulundu:
            son_top_id += 1
            yeni_barkod = f"IAD{bugun_barkod_prefix}{son_top_id:04d}"
            t_satir = [""] * len(top_baslik)
            t_satir[0] = str(son_top_id)
            t_satir[1] = renk_no
            t_satir[2] = f"İade ({fis_no.strip()})"
            t_satir[3] = yeni_barkod
            t_satir[4] = tr_sayi_yaz(donen_mt)
            t_satir[5] = tr_sayi_yaz(donen_kg)
            t_satir[6] = havuz_durum
            t_satir[7] = ""
            t_satir[8] = aktif_kullanici
            t_satir[9] = zaman_damgasi
            if raf_idx != -1:
                t_satir[raf_idx] = raf_val
            if konum_idx != -1:
                t_satir[konum_idx] = konum_metni
            top_satirlar.append(t_satir)
            hedef_kayit_top_id = str(son_top_id)

        son_svk_id += 1
        s_satir = [
            str(son_svk_id),
            fis_no.strip(),
            tarih_str.strip(),
            firma.strip(),
            renk_no,
            tr_sayi_yaz(-abs(donen_mt)),
            tr_sayi_yaz(-abs(donen_kg)),
            hedef_kayit_top_id,
            f"{aktif_kullanici} (İade)",
            zaman_damgasi,
        ]
        s_satir = s_satir[:len(svk_baslik)] + [""] * max(0, len(svk_baslik) - len(s_satir))
        yeni_svk_satirlari.append(s_satir)
        islenen_say += 1

    if islenen_say == 0:
        return 0

    ws_toplar.clear()
    ws_toplar.update("A1", [top_baslik] + top_satirlar, value_input_option="USER_ENTERED")
    ws_sevkiyat.append_rows(yeni_svk_satirlari, value_input_option="USER_ENTERED")
    return islenen_say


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


def _veriyi_hazirla(df_kartela, df_toplar, df_sevkiyat):
    svk_tam = df_sevkiyat.copy()
    svk_tam["fis_no_str"] = svk_tam["fis_no"].fillna("").astype(str).str.strip()
    svk_tam["renk_no"] = svk_tam["renk_no"].astype(str).str.strip()
    svk_tam["metre_num"] = svk_tam["metre"].apply(sayi_temizle)
    svk_tam["kg_num"] = svk_tam["kg"].apply(sayi_temizle)
    svk_tam["iade_mi"] = svk_tam["fis_no_str"].apply(_iade_fisi_mi) | (svk_tam["metre_num"] < 0)
    svk_tam["sevk_eden"] = svk_tam["sevk_eden"].fillna("").astype(str) if "sevk_eden" in svk_tam.columns else ""
    zaman_kolonu = "tarih_saat" if "tarih_saat" in svk_tam.columns else ("islem_zamani" if "islem_zamani" in svk_tam.columns else "")
    svk_tam["islem_zamani"] = svk_tam[zaman_kolonu].fillna("").astype(str) if zaman_kolonu else ""
    svk_tam["top_id_str"] = svk_tam["top_id"].fillna("").astype(str).str.strip() if "top_id" in svk_tam.columns else ""

    top_barkod_map = {}
    top_durum_map = {}
    top_raf_map = {}
    top_guncel_mt_map = {}
    if df_toplar is not None and not df_toplar.empty and "id" in df_toplar.columns:
        for _, tr in df_toplar.iterrows():
            tid_k = metin_hucre_temizle(tr.get("id", ""))
            if tid_k:
                top_barkod_map[tid_k] = barkod_temizle(tr.get("barkod", ""))
                top_durum_map[tid_k] = str(tr.get("durum", "")).strip()
                top_raf_map[tid_k] = str(tr.get("raf_no", "")).strip() if "raf_no" in df_toplar.columns else ""
                top_guncel_mt_map[tid_k] = sayi_temizle(tr.get("metre", 0))

    svk_tam["barkod_str"] = svk_tam["top_id_str"].map(top_barkod_map).fillna("")
    svk_tam["top_guncel_durum"] = svk_tam["top_id_str"].map(top_durum_map).fillna("Bilinmiyor")
    svk_tam["top_guncel_raf"] = svk_tam["top_id_str"].map(top_raf_map).fillna("")
    svk_tam["top_guncel_mt"] = svk_tam["top_id_str"].map(top_guncel_mt_map).fillna(0.0)

    k_map = df_kartela.copy() if not df_kartela.empty else pd.DataFrame(columns=["renk_no", "kalite_ad", "renk_adi"])
    k_map["renk_no"] = k_map["renk_no"].astype(str).str.strip()
    svk_tam = svk_tam.merge(k_map[["renk_no", "kalite_ad", "renk_adi"]], on="renk_no", how="left")
    svk_tam["kalite_ad"] = svk_tam["kalite_ad"].fillna("-")
    svk_tam["renk_adi"] = svk_tam["renk_adi"].fillna("")
    return svk_tam, k_map


def _render_normal_ceki_listeleri(svk_normal, k_map, df_toplar, df_sevkiyat, df_musteriler, aktif_kullanici):
    st.subheader("📄 Müşteri Çeki Listeleri")

    if svk_normal.empty:
        st.info("Henüz kesilmiş sevkiyat fişi yok.")
        return

    ozet_liste = []
    for fis_no_grp, grp in svk_normal.groupby("fis_no_str", sort=False):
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
        st.warning(f"⚠️ **{sec_fis_no}** numaralı çeki listesini iptal ettiğinizde içindeki toplar **Depo** stoğuna geri eklenecektir.")
        oc1, oc2 = st.columns(2)
        with oc1:
            if st.button("✅ Evet, İptal Et", type="primary", use_container_width=True, key="btn_iptal_onayla"):
                iade_adedi = ceki_listesi_iptal_ve_stoga_iade(sec_fis_no, aktif_kullanici)
                onbellegi_temizle()
                del st.session_state["iptal_onay_fis"]
                st.session_state["basari_mesaji"] = f"♻️ Fiş No **{sec_fis_no}** ({aktif_kullanici} tarafından) iptal edildi ve **{iade_adedi} top** Depo stoğuna geri eklendi!"
                st.rerun()
        with oc2:
            if st.button("❌ Vazgeç", use_container_width=True, key="btn_iptal_vazgec"):
                del st.session_state["iptal_onay_fis"]
                st.rerun()

    detay = svk_normal[svk_normal["fis_no_str"] == sec_fis_no].copy()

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


def _render_iade_listeleri(svk_normal, svk_iade, df_musteriler, aktif_kullanici):
    st.subheader("↩️ Gelen İade Listeleri")

    with st.expander("➕ Müşteriden İade Al (Sevk Edilen Toplardan Seç)", expanded=False):
        sevk_musterileri = sorted(
            [m.strip() for m in svk_normal["firma"].dropna().astype(str).unique().tolist() if m.strip()],
            key=_tr_alfabetik_anahtar,
        ) if not svk_normal.empty else []

        if not sevk_musterileri:
            st.info("Sistemde henüz sevk edilmiş müşteri kaydı bulunmuyor.")
        else:
            ic1, ic2, ic3 = st.columns([2, 1.1, 0.9])
            with ic1:
                sec_iade_firma = st.selectbox(
                    "1. İade Gönderen Müşteri *",
                    options=sevk_musterileri,
                    index=None,
                    placeholder="Müşteri seçin veya yazarak arayın...",
                    key="iade_al_musteri_sec",
                )
            with ic2:
                iade_fis_no = st.text_input(
                    "İade Fiş No (Otomatik)",
                    value=_sonraki_iade_fis_no_getir(pd.concat([svk_normal, svk_iade], ignore_index=True)),
                    key="iade_al_fis_no",
                )
            with ic3:
                iade_tarih = st.text_input(
                    "Tarih",
                    value=datetime.now().strftime("%d.%m.%Y"),
                    key="iade_al_tarih",
                )

            if sec_iade_firma:
                mus_sevk = svk_normal[svk_normal["firma"].astype(str).str.strip() == sec_iade_firma].copy()

                mus_iade = svk_iade[svk_iade["firma"].astype(str).str.strip() == sec_iade_firma] if not svk_iade.empty else pd.DataFrame()
                iade_edilen_idler = set()
                if not mus_iade.empty:
                    for _, ir in mus_iade.iterrows():
                        tid_i = str(ir.get("top_id_str", "")).strip()
                        if tid_i and str(ir.get("top_guncel_durum", "")).strip() in ("Depoda", "Hatalı"):
                            iade_edilen_idler.add(tid_i)

                if iade_edilen_idler:
                    mus_sevk = mus_sevk[~mus_sevk["top_id_str"].isin(iade_edilen_idler)].copy()

                mus_sevk = mus_sevk.iloc[::-1].reset_index(drop=True)

                if mus_sevk.empty:
                    st.warning(f"**{sec_iade_firma}** firmasına ait iade edilebilir açık sevkiyat topu kalmamış.")
                else:
                    st.caption(
                        f"📦 **{sec_iade_firma}** firmasına sevk edilen toplar ({len(mus_sevk)} adet). "
                        f"**İade ✓** kutusunu işaretleyin; çerçeveli **Dönen (mt) ✏️** kutusundan metreyi düzenleyebilir, **Depo ▾** sütunundan havuz seçebilirsiniz:"
                    )

                    state_veriler_key = f"iade_kalici_satirlar_{sec_iade_firma}"
                    editor_widget_key = f"iade_editor_sabit_{sec_iade_firma}"

                    mevcut_kayitlar = st.session_state.get(state_veriler_key, {})
                    guncel_kayitlar = {}
                    for idx_m, r_m in mus_sevk.iterrows():
                        satir_uid = str(r_m.get("id", idx_m)).strip()
                        eski = mevcut_kayitlar.get(satir_uid, {})
                        guncel_kayitlar[satir_uid] = {
                            "iade": bool(eski.get("iade", False)),
                            "donen_mt": float(eski.get("donen_mt", float(r_m["metre_num"]))),
                            "havuz": str(eski.get("havuz", "Depo ▾")),
                            "raf": str(eski.get("raf", "")),
                            "not": str(eski.get("not", "")),
                        }
                    st.session_state[state_veriler_key] = guncel_kayitlar

                    satir_uid_listesi = [str(r_m.get("id", idx_m)).strip() for idx_m, r_m in mus_sevk.iterrows()]

                    def _iade_tablo_degisti():
                        ed_state = st.session_state.get(editor_widget_key, {})
                        edited = ed_state.get("edited_rows", {}) if isinstance(ed_state, dict) else {}
                        if not edited:
                            return
                        kayit_sozluk = st.session_state.get(state_veriler_key, {})
                        for r_idx_str, deg in edited.items():
                            try:
                                r_i = int(r_idx_str)
                            except (ValueError, TypeError):
                                continue
                            if 0 <= r_i < len(satir_uid_listesi):
                                uid = satir_uid_listesi[r_i]
                                if uid in kayit_sozluk:
                                    if "İade" in deg:
                                        kayit_sozluk[uid]["iade"] = bool(deg["İade"])
                                    if "Dönen Mt" in deg and deg["Dönen Mt"] is not None:
                                        kayit_sozluk[uid]["donen_mt"] = sayi_temizle(deg["Dönen Mt"])
                                    if "Depo" in deg and deg["Depo"] is not None:
                                        kayit_sozluk[uid]["havuz"] = str(deg["Depo"]).strip() or "Depo ▾"
                                    if "Raf No" in deg and deg["Raf No"] is not None:
                                        kayit_sozluk[uid]["raf"] = str(deg["Raf No"]).strip()
                                    if "İade Notu" in deg and deg["İade Notu"] is not None:
                                        kayit_sozluk[uid]["not"] = str(deg["İade Notu"]).strip()
                        st.session_state[state_veriler_key] = kayit_sozluk

                    secim_tablosu_df = pd.DataFrame({
                        "İade": [guncel_kayitlar[uid]["iade"] for uid in satir_uid_listesi],
                        "Kalite": mus_sevk["kalite_ad"].values,
                        "Renk": [
                            f"{rn} {ra}".strip() if ra else str(rn)
                            for rn, ra in zip(mus_sevk["renk_no"].values, mus_sevk["renk_adi"].values)
                        ],
                        "Barkod / Top": [
                            b if b else (f"#{t}" if t else "-")
                            for b, t in zip(mus_sevk["barkod_str"].values, mus_sevk["top_id_str"].values)
                        ],
                        "Sevk Mt": mus_sevk["metre_num"].values,
                        "Dönen Mt": [guncel_kayitlar[uid]["donen_mt"] for uid in satir_uid_listesi],
                        "Depo": [guncel_kayitlar[uid]["havuz"] for uid in satir_uid_listesi],
                        "Raf No": [guncel_kayitlar[uid]["raf"] for uid in satir_uid_listesi],
                        "İade Notu": [guncel_kayitlar[uid]["not"] for uid in satir_uid_listesi],
                        "Sevk Fişi": mus_sevk["fis_no_str"].values,
                        "Sevk Tarihi": mus_sevk["tarih"].astype(str).values,
                    })

                    def _satir_vurgula(row):
                        secili_mi = bool(row.get("İade", False))
                        hatali_mi = "Hatalı" in str(row.get("Depo", ""))
                        if secili_mi:
                            baz = (
                                "background-color: #fde68a; color: #78350f; font-weight: 600;"
                                if hatali_mi
                                else "background-color: #fecaca; color: #7f1d1d; font-weight: 600;"
                            )
                        else:
                            baz = ""

                        stiller = []
                        for col_name in row.index:
                            if col_name == "Dönen Mt":
                                kutu_stili = (
                                    "border: 1.5px solid #dc2626; background-color: #ffffff; color: #111827; font-weight: 700;"
                                    if secili_mi
                                    else "border: 1.5px solid #94a3b8; background-color: #f8fafc; font-weight: 600;"
                                )
                                stiller.append(kutu_stili)
                            else:
                                stiller.append(baz)
                        return stiller

                    stil_tablo = secim_tablosu_df.style.apply(_satir_vurgula, axis=1)

                    st.data_editor(
                        stil_tablo,
                        use_container_width=True,
                        hide_index=True,
                        height=min(380, max(150, 42 + len(secim_tablosu_df) * 35)),
                        disabled=["Kalite", "Renk", "Barkod / Top", "Sevk Mt", "Sevk Fişi", "Sevk Tarihi"],
                        column_config={
                            "İade": st.column_config.CheckboxColumn("İade ✓", default=False, width="small"),
                            "Kalite": st.column_config.TextColumn("Kumaş Adı", width="medium"),
                            "Renk": st.column_config.TextColumn("Renk", width="medium"),
                            "Barkod / Top": st.column_config.TextColumn("Barkod / Top", width="small"),
                            "Sevk Mt": st.column_config.NumberColumn("Giden (mt)", format="%.2f", width="small"),
                            "Dönen Mt": st.column_config.NumberColumn(
                                "Dönen (mt) ✏️",
                                help="Metreyi değiştirmek için kutuya dokunun",
                                min_value=0.1,
                                step=0.5,
                                format="%.2f",
                                width="small",
                            ),
                            "Depo": st.column_config.SelectboxColumn(
                                "Depo ▾",
                                help="Dokunarak Depo veya Hatalı seçin",
                                options=["Depo ▾", "Hatalı ▾"],
                                default="Depo ▾",
                                width="small",
                            ),
                            "Raf No": st.column_config.TextColumn("Raf", width="small"),
                            "İade Notu": st.column_config.TextColumn("Not", width="medium"),
                            "Sevk Fişi": st.column_config.TextColumn("Fiş", width="small"),
                            "Sevk Tarihi": st.column_config.TextColumn("Tarih", width="small"),
                        },
                        on_change=_iade_tablo_degisti,
                        key=editor_widget_key,
                    )

                    secili_maske = secim_tablosu_df["İade"].fillna(False).astype(bool)
                    secili_satirlar = secim_tablosu_df[secili_maske]

                    sec_top_say = len(secili_satirlar)
                    sec_toplam_mt = float(secili_satirlar["Dönen Mt"].apply(sayi_temizle).sum()) if sec_top_say > 0 else 0.0
                    depo_say = int(secili_satirlar["Depo"].astype(str).str.contains("Depo").sum()) if sec_top_say > 0 else 0
                    hatali_say = int(secili_satirlar["Depo"].astype(str).str.contains("Hatalı").sum()) if sec_top_say > 0 else 0

                    st.caption(
                        f"↩️ **Seçili İade:** {sec_top_say} Top (**{sec_toplam_mt:.2f} mt**)  |  "
                        f"🟢 Depo: **{depo_say}**  •  ⚠️ Hatalı: **{hatali_say}**  →  Fiş: **{iade_fis_no.strip()}**"
                    )

                    if st.button("✅ Seçilenleri İade Al ve İade Listesi Oluştur", type="primary", use_container_width=True, key="btn_sevkten_iade_kaydet"):
                        if secili_satirlar.empty:
                            st.error("Listeden en az 1 top işaretlemelisiniz.")
                        elif not iade_fis_no.strip():
                            st.error("İade Fiş No boş bırakılamaz.")
                        else:
                            hazir_liste = []
                            for idx_i, ed_row in secili_satirlar.iterrows():
                                kaynak_row = mus_sevk.loc[idx_i]
                                donen_mt_v = sayi_temizle(ed_row["Dönen Mt"])
                                sevk_mt_v = float(kaynak_row["metre_num"])
                                if donen_mt_v <= 0 or donen_mt_v > (sevk_mt_v + 0.5):
                                    st.error(f"Dönen metre ({donen_mt_v:.2f} mt), giden metreden ({sevk_mt_v:.2f} mt) büyük veya 0 olamaz.")
                                    st.stop()
                                depo_temiz = "Hatalı" if "Hatalı" in str(ed_row["Depo"]) else "Depo"
                                hazir_liste.append({
                                    "top_id": kaynak_row["top_id_str"],
                                    "Renk No": kaynak_row["renk_no"],
                                    "Sevk Mt": sevk_mt_v,
                                    "Sevk Kg": float(kaynak_row["kg_num"]),
                                    "Dönen Mt": donen_mt_v,
                                    "Durum": depo_temiz,
                                    "Raf No": str(ed_row["Raf No"]).strip(),
                                    "İade Notu": str(ed_row["İade Notu"]).strip(),
                                })

                            with st.spinner("İade fişi oluşturuluyor ve toplar stoğa işleniyor..."):
                                islenen = sevk_gecmisinden_iade_kaydet(
                                    sec_iade_firma,
                                    iade_fis_no.strip(),
                                    iade_tarih.strip(),
                                    pd.DataFrame(hazir_liste),
                                    aktif_kullanici,
                                )
                            st.session_state.pop(state_veriler_key, None)
                            st.session_state.pop(editor_widget_key, None)
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"↩️ **{iade_fis_no.strip()}** ({sec_iade_firma}) oluşturuldu ve **{islenen} top** stoğa aktarıldı!"
                            st.rerun()

    if svk_iade.empty:
        st.info("Henüz kaydedilmiş müşteri iade listesi bulunmuyor.")
        return

    iade_ozet_liste = []
    for fis_no_grp, grp in svk_iade.groupby("fis_no_str", sort=False):
        tarih_str = str(grp["tarih"].iloc[0])
        tarih_dt = pd.to_datetime(tarih_str, format="%d.%m.%Y", errors="coerce")
        yapanlar = sorted({x.strip() for x in grp["sevk_eden"].tolist() if x.strip()}, key=_tr_alfabetik_anahtar)
        zamanlar = [x.strip() for x in grp["islem_zamani"].tolist() if x.strip()]

        durum_sayim = grp["top_guncel_durum"].value_counts().to_dict()
        durum_parca = []
        if durum_sayim.get("Depoda", 0):
            durum_parca.append(f"🟢 {durum_sayim['Depoda']} Depo")
        if durum_sayim.get("Hatalı", 0):
            durum_parca.append(f"⚠️ {durum_sayim['Hatalı']} Hatalı")
        if durum_sayim.get("Sevk Edildi", 0):
            durum_parca.append(f"🚚 {durum_sayim['Sevk Edildi']} Tekrar Sevk")

        iade_ozet_liste.append({
            "Tarih": tarih_dt if pd.notna(tarih_dt) else pd.NaT,
            "Tarih_Metin": tarih_str,
            "İade Fiş No": str(fis_no_grp),
            "Müşteri / Firma": str(grp["firma"].iloc[0]).strip(),
            "Kumaşlar": ", ".join(sorted(grp["kalite_ad"].unique().tolist(), key=_tr_alfabetik_anahtar)),
            "Renkler": ", ".join(sorted(grp["renk_no"].unique().tolist(), key=_tr_alfabetik_anahtar)),
            "Top": len(grp),
            "İade Metre (mt)": round(float(grp["metre_num"].abs().sum()), 2),
            "İade Kilo (kg)": round(float(grp["kg_num"].abs().sum()), 2),
            "Güncel Stok Durumu": " | ".join(durum_parca) if durum_parca else "-",
            "Kaydeden": ", ".join(yapanlar) if yapanlar else "-",
            "İşlem Zamanı": zamanlar[-1] if zamanlar else tarih_str,
        })

    iade_ozet_df = pd.DataFrame(iade_ozet_liste).iloc[::-1].reset_index(drop=True)

    if1, if2 = st.columns([1.4, 1.0])
    with if1:
        iade_arama = st.text_input(
            "🔍 İade Listesi Ara",
            placeholder="Müşteri, kumaş, renk veya İade Fiş No...",
            key="iade_arama",
        )
    with if2:
        iade_musteriler = ["Tümü"] + sorted(
            [m for m in iade_ozet_df["Müşteri / Firma"].unique().tolist() if m],
            key=_tr_alfabetik_anahtar,
        )
        secili_iade_musteri = st.selectbox("Müşteri Filtrele", iade_musteriler, key="iade_musteri_filtre")

    gosterilen_iadeler = iade_ozet_df.copy()
    if secili_iade_musteri != "Tümü":
        gosterilen_iadeler = gosterilen_iadeler[gosterilen_iadeler["Müşteri / Firma"] == secili_iade_musteri]

    if iade_arama.strip():
        q = tr_kucuk(iade_arama.strip())
        maske = (
            gosterilen_iadeler["Müşteri / Firma"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_iadeler["Kumaşlar"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_iadeler["Renkler"].apply(lambda x: q in tr_kucuk(x)) |
            gosterilen_iadeler["İade Fiş No"].apply(lambda x: q in tr_kucuk(x))
        )
        gosterilen_iadeler = gosterilen_iadeler[maske]

    gosterilen_iadeler = gosterilen_iadeler.reset_index(drop=True)

    if gosterilen_iadeler.empty:
        st.warning("Filtre ile eşleşen iade fişi bulunamadı.")
        return

    im1, im2, im3, im4 = st.columns(4)
    im1.metric("İade Fişi", f"{len(gosterilen_iadeler)} Fiş")
    im2.metric("Dönen Top", f"{int(gosterilen_iadeler['Top'].sum())} Top")
    im3.metric("Toplam İade (mt)", f"{float(gosterilen_iadeler['İade Metre (mt)'].sum()):.2f} mt")
    im4.metric("Toplam İade (kg)", f"{float(gosterilen_iadeler['İade Kilo (kg)'].sum()):.2f} kg")

    st.caption("↕️ Detay görmek ve iade makbuzu PDF'i indirmek için bir satıra dokunun.")

    iade_secim = st.dataframe(
        gosterilen_iadeler[["Tarih", "İade Fiş No", "Müşteri / Firma", "Kumaşlar", "Top", "İade Metre (mt)", "Güncel Stok Durumu"]],
        use_container_width=True,
        hide_index=True,
        height=440,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "Tarih": st.column_config.DateColumn("Tarih", format="DD.MM.YYYY", width="small"),
            "İade Fiş No": st.column_config.TextColumn("İade Fiş No", width="medium"),
            "Müşteri / Firma": st.column_config.TextColumn("Müşteri / Firma", width="medium"),
            "Kumaşlar": st.column_config.TextColumn("Kumaşlar", width="large"),
            "Top": st.column_config.NumberColumn("Top", format="%d", width="small"),
            "İade Metre (mt)": st.column_config.NumberColumn("İade (mt)", format="%.2f", width="small"),
            "Güncel Stok Durumu": st.column_config.TextColumn("Güncel Stok Durumu", width="medium"),
        },
        key=f"iade_tablosu_secim_{secili_iade_musteri}",
    )

    secili_indeksler = iade_secim.selection.rows if iade_secim and iade_secim.selection else []
    if not secili_indeksler or secili_indeksler[0] >= len(gosterilen_iadeler):
        return

    sec_satir = gosterilen_iadeler.iloc[secili_indeksler[0]]
    sec_iade_fis = sec_satir["İade Fiş No"]
    iade_firma_secili = sec_satir["Müşteri / Firma"]
    iade_tarih_secili = sec_satir["Tarih_Metin"]
    _, iade_tel_secili = musteri_tam_adres_bul(df_musteriler, iade_firma_secili)
    iade_eposta_secili = _musteri_eposta_bul(df_musteriler, iade_firma_secili)

    st.markdown("---")
    h_c1, h_c2 = st.columns([3, 1])
    with h_c1:
        st.markdown(f"#### ↩️ İade Fişi: **{sec_iade_fis}** — {iade_firma_secili} ({iade_tarih_secili})")
        st.caption(f"👤 **Kaydeden:** {sec_satir['Kaydeden']}  |  🕒 **İşlem Zamanı:** {sec_satir['İşlem Zamanı']}")
    with h_c2:
        if st.button("🗑️ İade Fişini Sil", use_container_width=True, key=f"btn_iade_sil_{sec_iade_fis}"):
            st.session_state["iade_iptal_onay"] = sec_iade_fis

    if st.session_state.get("iade_iptal_onay") == sec_iade_fis:
        st.warning(f"⚠️ **{sec_iade_fis}** numaralı iade kaydını sildiğinizde toplar tekrar sevk edilmiş durumuna dönecektir.")
        ic_o1, ic_o2 = st.columns(2)
        with ic_o1:
            if st.button("✅ Evet, İade Kaydını Sil", type="primary", use_container_width=True, key="btn_iade_sil_onay"):
                silinen_say = iade_fisi_iptal_et(sec_iade_fis)
                onbellegi_temizle()
                del st.session_state["iade_iptal_onay"]
                st.session_state["basari_mesaji"] = f"🗑️ İade fişi **{sec_iade_fis}** ({silinen_say} kalem) silindi."
                st.rerun()
        with ic_o2:
            if st.button("❌ Vazgeç", use_container_width=True, key="btn_iade_sil_vazgec"):
                del st.session_state["iade_iptal_onay"]
                st.rerun()

    iade_detay = svk_iade[svk_iade["fis_no_str"] == sec_iade_fis].sort_values(
        by=["kalite_ad", "renk_no"],
        key=lambda s: s.map(_tr_alfabetik_anahtar),
    ).reset_index(drop=True)

    durum_rozet_map = {
        "Depoda": "🟢 Depo",
        "Hatalı": "⚠️ Hatalı Havuz",
        "Sevk Edildi": "🚚 Tekrar Sevk Edildi",
    }

    ekran_iade_df = pd.DataFrame({
        "Barkod": iade_detay["barkod_str"].replace("", "-"),
        "Kalite Adı": iade_detay["kalite_ad"],
        "Renk No": iade_detay["renk_no"],
        "Renk Adı": iade_detay["renk_adi"],
        "İade Metre (mt)": iade_detay["metre_num"].abs(),
        "İade Kilo (kg)": iade_detay["kg_num"].abs(),
        "Güncel Durum": iade_detay["top_guncel_durum"].map(durum_rozet_map).fillna(iade_detay["top_guncel_durum"]),
        "Raf": iade_detay["top_guncel_raf"].replace("", "-"),
    })
    st.dataframe(ekran_iade_df, use_container_width=True, hide_index=True)

    pdf_iade_df = pd.DataFrame({
        "Barkod": iade_detay["barkod_str"].replace("", "-"),
        "Kalite Adı": iade_detay["kalite_ad"],
        "Renk No": iade_detay["renk_no"],
        "Renk Adı": iade_detay["renk_adi"],
        "Metre (mt)": iade_detay["metre_num"].abs(),
        "Kilo (kg)": iade_detay["kg_num"].abs(),
    })

    iade_kagit = st.radio("Makbuz Sayfa Boyutu", ["A5", "A4 (Yedek)"], horizontal=True, key="iade_pdf_kagit_boyutu")
    iade_format = "A4" if iade_kagit.startswith("A4") else "A5"
    iade_pdf_bytes = pdf_olustur(pdf_iade_df, sec_iade_fis, f"{iade_firma_secili} (İADE TESLİM ALMA)", iade_tarih_secili, format_tipi=iade_format)
    guvenli_f = "".join([c if c.isalnum() or c in (" ", "-", "_") else "_" for c in iade_firma_secili]).strip()
    iade_dosya_adi = f"Iade_Makbuzu_{sec_iade_fis}_{guvenli_f}.pdf"

    st.markdown("#### İade Makbuzu İşlemleri")
    ir1, ir2, ir3 = st.columns(3)
    with ir1:
        pdf_direkt_ac_butonu_ciz(iade_pdf_bytes, iade_dosya_adi, f"iade_prev_{sec_iade_fis}_{iade_format}")
    with ir2:
        st.download_button("📥 PDF İndir", iade_pdf_bytes, iade_dosya_adi, "application/pdf", type="primary", use_container_width=True, key=f"btn_iade_indir_{sec_iade_fis}")
    with ir3:
        whatsapp_pdf_gonder_butonu_ciz(iade_pdf_bytes, iade_dosya_adi, iade_firma_secili, iade_tel_secili, "📲 WhatsApp", f"iade_wa_{sec_iade_fis}_{iade_format}")

    if iade_eposta_secili and "@" in iade_eposta_secili:
        if st.button(f"📧 İade Makbuzunu Müşteriye Mail At ({iade_eposta_secili})", use_container_width=True, key=f"btn_iade_mail_{sec_iade_fis}"):
            with st.spinner("İade makbuzu gönderiliyor..."):
                mail_ok, mail_mesaj = ceki_listesi_otomatik_mail_gonder(
                    musteri_eposta=iade_eposta_secili,
                    firma_adi=iade_firma_secili,
                    fis_no=sec_iade_fis,
                    tarih=iade_tarih_secili,
                    top_sayisi=len(pdf_iade_df),
                    toplam_mt=float(pdf_iade_df["Metre (mt)"].sum()),
                    toplam_kg=float(pdf_iade_df["Kilo (kg)"].sum()),
                    pdf_bytes=iade_pdf_bytes,
                    dosya_adi=iade_dosya_adi,
                    sadece_musteri=True,
                )
            st.session_state["mail_sonucu"] = ("success" if mail_ok else "error", f"{'✅' if mail_ok else '⚠️'} {mail_mesaj}")
            st.rerun()


def _render_sevk_iade_ozeti(svk_tam):
    st.subheader("⚖️ Müşteri Sevk & İade Özeti")

    df_analiz = svk_tam.copy()
    df_analiz["tarih_dt"] = pd.to_datetime(df_analiz["tarih"], format="%d.%m.%Y", errors="coerce")

    bugun = datetime.now().date()
    bu_ay_basi = bugun.replace(day=1)
    gecen_ay_sonu = bu_ay_basi - pd.Timedelta(days=1)
    gecen_ay_basi = gecen_ay_sonu.replace(day=1)
    uc_ay_once = bugun - pd.Timedelta(days=90)

    fc1, fc2 = st.columns([1.2, 1.2])
    with fc1:
        donem_secimi = st.selectbox(
            "Dönem Seçin",
            ["Bu Ay", "Geçen Ay", "Son 90 Gün", "Tüm Zamanlar"],
            index=0,
            key="ozet_donem_sec",
        )
    with fc2:
        tum_firmalar = sorted(
            [f.strip() for f in df_analiz["firma"].dropna().astype(str).unique().tolist() if f.strip()],
            key=_tr_alfabetik_anahtar,
        )
        secili_firma = st.selectbox("Müşteri Filtrele", ["Tümü"] + tum_firmalar, key="ozet_firma_sec")

    if donem_secimi == "Bu Ay":
        df_analiz = df_analiz[df_analiz["tarih_dt"].dt.date >= bu_ay_basi]
    elif donem_secimi == "Geçen Ay":
        df_analiz = df_analiz[(df_analiz["tarih_dt"].dt.date >= gecen_ay_basi) & (df_analiz["tarih_dt"].dt.date <= gecen_ay_sonu)]
    elif donem_secimi == "Son 90 Gün":
        df_analiz = df_analiz[df_analiz["tarih_dt"].dt.date >= uc_ay_once]

    if secili_firma != "Tümü":
        df_analiz = df_analiz[df_analiz["firma"].astype(str).str.strip() == secili_firma]

    if df_analiz.empty:
        st.info("Seçili dönem ve filtrede kayıt bulunmuyor.")
        return

    normal_kayit = df_analiz[~df_analiz["iade_mi"]]
    iade_kayit = df_analiz[df_analiz["iade_mi"]]

    brut_sevk_mt = float(normal_kayit["metre_num"].sum())
    brut_sevk_top = int(len(normal_kayit))
    toplam_iade_mt = float(iade_kayit["metre_num"].abs().sum())
    toplam_iade_top = int(len(iade_kayit))
    net_satis_mt = round(brut_sevk_mt - toplam_iade_mt, 2)
    iade_orani = (toplam_iade_mt / brut_sevk_mt * 100.0) if brut_sevk_mt > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("🚚 Brüt Sevk", f"{brut_sevk_mt:,.2f} mt", f"{brut_sevk_top} Top")
    k2.metric("↩️ Toplam İade", f"{toplam_iade_mt:,.2f} mt", f"{toplam_iade_top} Top")
    k3.metric("⚖️ Net Kalan Satış", f"{net_satis_mt:,.2f} mt", f"{brut_sevk_top - toplam_iade_top} Net Top")
    k4.metric("📊 İade Oranı", f"%{iade_orani:.1f}")

    st.markdown("---")
    st.markdown("#### 🏢 Müşteri Bazlı Sevk & İade Dengesi")

    df_analiz["firma_temiz"] = df_analiz["firma"].fillna("Tanımsız").astype(str).str.strip()
    musteri_satirlari = []
    for firma_adi, grp in df_analiz.groupby("firma_temiz"):
        g_sevk = grp[~grp["iade_mi"]]
        g_iade = grp[grp["iade_mi"]]
        s_mt = round(float(g_sevk["metre_num"].sum()), 2)
        i_mt = round(float(g_iade["metre_num"].abs().sum()), 2)
        n_mt = round(s_mt - i_mt, 2)
        oran = round((i_mt / s_mt * 100.0), 1) if s_mt > 0 else (100.0 if i_mt > 0 else 0.0)
        musteri_satirlari.append({
            "Müşteri / Firma": firma_adi,
            "Sevk Fişi": int(g_sevk["fis_no_str"].nunique()),
            "Brüt Sevk (mt)": s_mt,
            "İade Fişi": int(g_iade["fis_no_str"].nunique()),
            "İade (mt)": i_mt,
            "Net Satış (mt)": n_mt,
            "İade %": oran,
        })

    ozet_tablo_df = pd.DataFrame(musteri_satirlari).sort_values("Net Satış (mt)", ascending=False).reset_index(drop=True)

    st.dataframe(
        ozet_tablo_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Sevk Fişi": st.column_config.NumberColumn(format="%d", width="small"),
            "Brüt Sevk (mt)": st.column_config.NumberColumn(format="%.2f", width="small"),
            "İade Fişi": st.column_config.NumberColumn(format="%d", width="small"),
            "İade (mt)": st.column_config.NumberColumn(format="%.2f", width="small"),
            "Net Satış (mt)": st.column_config.NumberColumn(format="%.2f", width="small"),
            "İade %": st.column_config.NumberColumn(format="%.1f%%", width="small"),
        },
    )

    st.markdown("#### 🧵 Kumaş Kalitesi Bazlı Net Satış & İade Dağılımı")
    kalite_satirlari = []
    for k_ad, grp in df_analiz.groupby("kalite_ad"):
        g_sevk = grp[~grp["iade_mi"]]
        g_iade = grp[grp["iade_mi"]]
        s_mt = round(float(g_sevk["metre_num"].sum()), 2)
        i_mt = round(float(g_iade["metre_num"].abs().sum()), 2)
        kalite_satirlari.append({
            "Kumaş Kalitesi": k_ad,
            "Brüt Sevk (mt)": s_mt,
            "İade (mt)": i_mt,
            "Net Satış (mt)": round(s_mt - i_mt, 2),
        })
    kalite_ozet_df = pd.DataFrame(kalite_satirlari).sort_values("Net Satış (mt)", ascending=False).reset_index(drop=True)
    st.dataframe(
        kalite_ozet_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Brüt Sevk (mt)": st.column_config.NumberColumn(format="%.2f"),
            "İade (mt)": st.column_config.NumberColumn(format="%.2f"),
            "Net Satış (mt)": st.column_config.NumberColumn(format="%.2f"),
        },
    )


def render_ceki_listesi(df_kartela, df_toplar, df_sevkiyat, df_musteriler, aktif_kullanici):
    if "mail_sonucu" in st.session_state:
        durum_tip, durum_metin = st.session_state["mail_sonucu"]
        if durum_tip == "success":
            st.success(durum_metin)
        else:
            st.error(durum_metin)
        del st.session_state["mail_sonucu"]

    alt_sekmeler = ["📋 Çeki Listeleri", "↩️ İade Listeleri", "⚖️ Sevk & İade Özeti"]
    secilen_alt_sekme = st.radio(
        "Çeki ve İade Görünümü",
        alt_sekmeler,
        horizontal=True,
        label_visibility="collapsed",
        key="ceki_alt_sekme_secimi",
    )

    if df_sevkiyat is None or df_sevkiyat.empty:
        st.info("Henüz kesilmiş sevkiyat veya iade fişi bulunmuyor.")
        return

    svk_tam, k_map = _veriyi_hazirla(df_kartela, df_toplar, df_sevkiyat)
    svk_normal = svk_tam[~svk_tam["iade_mi"]].copy()
    svk_iade = svk_tam[svk_tam["iade_mi"]].copy()

    if secilen_alt_sekme == "📋 Çeki Listeleri":
        _render_normal_ceki_listeleri(svk_normal, k_map, df_toplar, df_sevkiyat, df_musteriler, aktif_kullanici)
    elif secilen_alt_sekme == "↩️ İade Listeleri":
        _render_iade_listeleri(svk_normal, svk_iade, df_musteriler, aktif_kullanici)
    elif secilen_alt_sekme == "⚖️ Sevk & İade Özeti":
        _render_sevk_iade_ozeti(svk_tam)
