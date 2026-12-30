import streamlit as st
import streamlit.components.v1 as components
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont
import io
import pandas as pd
import os
import sys
import base64
import urllib.request
from datetime import datetime
from utils import sayi_temizle, tr_kucuk, telefon_whatsapp_formatla


def sabit_logo_yol_getir():
    adaylar = [
        "logo_hd.png", "logo_hd.jpg", "logo_hd.jpeg",
        "LOGO_HD.png", "LOGO_HD.jpg",
        "logo.png", "logo.jpg", "logo.jpeg",
        "LOGO.png", "LOGO.jpg", "LOGO.jpeg",
        "haccar_logo.png", "haccar_logo.jpg",
        "assets/logo.png", "assets/logo.jpg",
    ]
    for p in adaylar:
        if os.path.exists(p):
            return p
    return None


def _yerel_paket_font_bul(kalin=False):
    hedef_isimler = (
        ["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "FreeSansBold.ttf", "NotoSans-Bold.ttf"]
        if kalin
        else ["DejaVuSans.ttf", "LiberationSans-Regular.ttf", "FreeSans.ttf", "NotoSans-Regular.ttf"]
    )
    arama_kokleri = [
        ".",
        "assets",
        "fonts",
        "/usr/share/fonts",
        "/usr/local/share/fonts",
        os.path.dirname(sys.executable),
    ]
    for p in sys.path:
        if p and os.path.isdir(p):
            arama_kokleri.append(p)

    for kok in arama_kokleri:
        if not os.path.exists(kok):
            continue
        for isim in hedef_isimler:
            aday = os.path.join(kok, isim)
            if os.path.isfile(aday) and os.path.getsize(aday) > 10000:
                return aday
        if "site-packages" in kok or "/usr/share/fonts" in kok:
            for root, _, files in os.walk(kok):
                for isim in hedef_isimler:
                    if isim in files:
                        tam = os.path.join(root, isim)
                        if os.path.getsize(tam) > 10000:
                            return tam
    return None


def font_hazirla():
    yerel = _yerel_paket_font_bul(kalin=False)
    if yerel:
        return yerel

    hedef = "/tmp/NotoSans-Regular.ttf"
    if os.path.exists(hedef) and os.path.getsize(hedef) > 10000:
        return hedef

    urller = [
        "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSans/NotoSans-Regular.ttf",
        "https://cdn.jsdelivr.net/gh/googlefonts/noto-fonts@main/hinted/ttf/NotoSans/NotoSans-Regular.ttf",
        "https://cdnjs.cloudflare.com/ajax/libs/pdfmake/0.2.7/fonts/Roboto/Roboto-Regular.ttf",
    ]
    for url in urller:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp, open(hedef, "wb") as out:
                out.write(resp.read())
            if os.path.exists(hedef) and os.path.getsize(hedef) > 10000:
                return hedef
        except Exception:
            continue
    return None


def font_bold_hazirla():
    yerel = _yerel_paket_font_bul(kalin=True)
    if yerel:
        return yerel

    hedef = "/tmp/NotoSans-Bold.ttf"
    if os.path.exists(hedef) and os.path.getsize(hedef) > 10000:
        return hedef

    urller = [
        "https://github.com/googlefonts/noto-fonts/raw/main/hinted/ttf/NotoSans/NotoSans-Bold.ttf",
        "https://cdn.jsdelivr.net/gh/googlefonts/noto-fonts@main/hinted/ttf/NotoSans/NotoSans-Bold.ttf",
        "https://cdnjs.cloudflare.com/ajax/libs/pdfmake/0.2.7/fonts/Roboto/Roboto-Medium.ttf",
    ]
    for url in urller:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp, open(hedef, "wb") as out:
                out.write(resp.read())
            if os.path.exists(hedef) and os.path.getsize(hedef) > 10000:
                return hedef
        except Exception:
            continue
    return font_hazirla()


def _latin1_guvenli_metin(metin):
    tr_map = str.maketrans({
        "ç": "c", "ğ": "g", "ı": "i", "İ": "I", "ö": "o", "ş": "s", "ü": "u",
        "Ç": "C", "Ğ": "G", "Ö": "O", "Ş": "S", "Ü": "U",
        "•": "-", "—": "-", "–": "-", "“": '"', "”": '"', "’": "'", "‘": "'",
    })
    temiz = str(metin or "").translate(tr_map)
    return temiz.encode("latin-1", errors="ignore").decode("latin-1")


def pdf_olustur(ceki_df, fis_no, firma_adi, tarih, format_tipi="A5"):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    logo_path = sabit_logo_yol_getir()

    is_a4 = str(format_tipi).upper() == "A4"
    pdf = FPDF(orientation="P", unit="mm", format="A4" if is_a4 else "A5")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    font_adi = "Helvetica"
    tr_temizle = _latin1_guvenli_metin
    if font_path:
        try:
            pdf.add_font("TrFont", "", font_path)
            pdf.add_font("TrFont", "B", font_bold_path or font_path)
            font_adi = "TrFont"
            tr_temizle = lambda s: str(s or "")
        except Exception:
            font_adi = "Helvetica"
            tr_temizle = _latin1_guvenli_metin

    sayfa_w = 210.0 if is_a4 else 148.0
    sayfa_h = 297.0 if is_a4 else 210.0
    margin_x = 8.0 if is_a4 else 5.0
    ust_margin = 7.0 if is_a4 else 5.0
    alt_sinir_y = sayfa_h - (10.0 if is_a4 else 8.0)
    icerik_w = sayfa_w - (margin_x * 2)

    def sayfa_ust_bilgi_ciz(ilk_sayfa=True):
        if logo_path and os.path.exists(logo_path):
            logo_w = 34.0 if is_a4 else 26.0
            pdf.image(logo_path, x=margin_x, y=ust_margin, w=logo_w)

        pdf.set_xy(margin_x, ust_margin + 0.5)
        pdf.set_font(font_adi, "B", 13.5 if is_a4 else 10.5)
        pdf.set_text_color(15, 23, 42)
        pdf.cell(icerik_w, 5.2, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")

        pdf.set_x(margin_x)
        pdf.set_font(font_adi, "", 8.8 if is_a4 else 7.2)
        pdf.set_text_color(51, 65, 85)
        pdf.cell(icerik_w, 4.2, tr_temizle(f"Fiş No: {fis_no}  |  Tarih: {tarih}"), ln=True, align="R")

        musteri_y = ust_margin + (15.0 if is_a4 else 11.5)
        pdf.set_xy(margin_x, musteri_y)
        pdf.set_font(font_adi, "B", 12.0 if is_a4 else 9.5)
        pdf.set_text_color(15, 23, 42)
        firma_temiz = str(firma_adi or "").strip().upper()
        pdf.cell(icerik_w, 5.5, tr_temizle(f"Müşteri / Firma: {firma_temiz}"), ln=True, align="L")

        cizgi_y = musteri_y + (6.2 if is_a4 else 5.2)
        pdf.set_draw_color(120, 120, 120)
        pdf.set_line_width(0.25)
        pdf.line(margin_x, cizgi_y, margin_x + icerik_w, cizgi_y)
        return cizgi_y + (2.5 if is_a4 else 2.0)

    tablo_baslangic_y = sayfa_ust_bilgi_ciz(ilk_sayfa=True)

    # Çoklu yan yana sütun yapısı (A5'te 3 sütun, A4'te 4 sütun)
    sutun_sayisi = 4 if is_a4 else 3
    sutun_bosluk = 3.0 if is_a4 else 2.2
    blok_w = (icerik_w - sutun_bosluk * (sutun_sayisi - 1)) / sutun_sayisi

    has_barkod = "Barkod" in ceki_df.columns
    if has_barkod:
        # No | Barkod | Mt | Kg
        ic_oranlar = [0.13, 0.37, 0.26, 0.24]
    else:
        # No | Mt | Kg
        ic_oranlar = [0.22, 0.40, 0.38]

    ic_widths = [blok_w * o for o in ic_oranlar]
    row_h = 4.3 if is_a4 else 3.55
    grup_baslik_h = 4.6 if is_a4 else 3.8

    df_work = ceki_df.copy().reset_index(drop=True)
    df_work["_kalite"] = df_work.get("Kalite Adı", pd.Series(["-"] * len(df_work))).fillna("-").astype(str).str.strip()
    df_work["_renk_no"] = df_work.get("Renk No", pd.Series([""] * len(df_work))).fillna("").astype(str).str.strip()
    df_work["_renk_adi"] = df_work.get("Renk Adı", pd.Series([""] * len(df_work))).fillna("").astype(str).str.strip()
    df_work["_mt"] = df_work["Metre (mt)"].apply(sayi_temizle)
    df_work["_kg"] = df_work["Kilo (kg)"].apply(sayi_temizle)

    # Gruplama anahtarı: Kalite Adı + Renk No + Renk Adı (orijinal sırayı korur)
    gruplar = []
    grup_sirasi = []
    grup_sozluk = {}
    for _, row in df_work.iterrows():
        renk_parca = " ".join([p for p in [row["_renk_no"], row["_renk_adi"]] if p and p != "-"]).strip()
        baslik_metni = f"{row['_kalite']} — {renk_parca}" if renk_parca else row["_kalite"]
        if baslik_metni not in grup_sozluk:
            grup_sozluk[baslik_metni] = []
            grup_sirasi.append(baslik_metni)
        grup_sozluk[baslik_metni].append(row)

    for b in grup_sirasi:
        gruplar.append((b, grup_sozluk[b]))

    aktif_sutun = 0
    cur_y = tablo_baslangic_y
    sutun_max_y = [tablo_baslangic_y] * sutun_sayisi

    def sutun_x_getir(s_idx):
        return margin_x + s_idx * (blok_w + sutun_bosluk)

    def sutun_baslik_ciz(s_idx, y_pos):
        x0 = sutun_x_getir(s_idx)
        pdf.set_draw_color(100, 116, 139)
        pdf.set_line_width(0.25)
        pdf.line(x0, y_pos, x0 + blok_w, y_pos)

        pdf.set_xy(x0, y_pos + 0.4)
        pdf.set_font(font_adi, "B", 6.8 if is_a4 else 5.6)
        pdf.set_text_color(15, 23, 42)
        if has_barkod:
            basliklar = ["No", "Barkod", "Mt", "Kg"]
            hizalar = ["C", "L", "R", "R"]
        else:
            basliklar = ["No", "Mt", "Kg"]
            hizalar = ["C", "R", "R"]

        for i, b_txt in enumerate(basliklar):
            pdf.cell(ic_widths[i], row_h, tr_temizle(b_txt), border=0, align=hizalar[i])

        alt_cizgi_y = y_pos + row_h + 0.5
        pdf.line(x0, alt_cizgi_y, x0 + blok_w, alt_cizgi_y)
        return alt_cizgi_y + 0.5

    def sonraki_sutun_veya_sayfa():
        nonlocal aktif_sutun, cur_y, sutun_max_y
        if aktif_sutun + 1 < sutun_sayisi:
            aktif_sutun += 1
            cur_y = tablo_baslangic_y
            cur_y = sutun_baslik_ciz(aktif_sutun, cur_y)
        else:
            pdf.add_page()
            yeni_bas = sayfa_ust_bilgi_ciz(ilk_sayfa=False)
            aktif_sutun = 0
            sutun_max_y = [yeni_bas] * sutun_sayisi
            cur_y = sutun_baslik_ciz(aktif_sutun, yeni_bas)

    cur_y = sutun_baslik_ciz(aktif_sutun, cur_y)

    for baslik_metni, satirlar in gruplar:
        # En az grup başlığı + 1 satır sığmıyorsa yeni sütuna geç
        min_gereken = grup_baslik_h + row_h + 1.0
        if cur_y + min_gereken > alt_sinir_y:
            sonraki_sutun_veya_sayfa()

        x0 = sutun_x_getir(aktif_sutun)
        pdf.set_xy(x0, cur_y)
        pdf.set_fill_color(226, 232, 240)
        pdf.set_text_color(15, 23, 42)
        pdf.set_font(font_adi, "B", 6.2 if is_a4 else 5.1)
        pdf.cell(blok_w, grup_baslik_h, tr_temizle(baslik_metni.upper()), border=0, align="C", fill=True)
        cur_y += grup_baslik_h + 0.3

        grup_mt = 0.0
        grup_kg = 0.0

        for idx, r in enumerate(satirlar):
            if cur_y + row_h > alt_sinir_y:
                sonraki_sutun_veya_sayfa()
                x0 = sutun_x_getir(aktif_sutun)
                pdf.set_xy(x0, cur_y)
                pdf.set_fill_color(226, 232, 240)
                pdf.set_text_color(15, 23, 42)
                pdf.set_font(font_adi, "B", 6.2 if is_a4 else 5.1)
                pdf.cell(blok_w, grup_baslik_h, tr_temizle(f"{baslik_metni.upper()} (DEVAM)"), border=0, align="C", fill=True)
                cur_y += grup_baslik_h + 0.3

            x0 = sutun_x_getir(aktif_sutun)
            mt_v = float(r["_mt"])
            kg_v = float(r["_kg"])
            grup_mt += mt_v
            grup_kg += kg_v

            pdf.set_xy(x0, cur_y)
            pdf.set_font(font_adi, "", 6.5 if is_a4 else 5.4)
            pdf.set_text_color(15, 23, 42)

            if has_barkod:
                barkod_str = str(r.get("Barkod", "-")).strip()
                hucreler = [str(idx + 1), barkod_str[:14], f"{mt_v:.2f}", f"{kg_v:.2f}"]
                hizalar = ["C", "L", "R", "R"]
            else:
                hucreler = [str(idx + 1), f"{mt_v:.2f}", f"{kg_v:.2f}"]
                hizalar = ["C", "R", "R"]

            for i, val in enumerate(hucreler):
                pdf.cell(ic_widths[i], row_h, tr_temizle(val), border=0, align=hizalar[i])

            cur_y += row_h
            pdf.set_draw_color(226, 232, 240)
            pdf.set_line_width(0.15)
            pdf.line(x0, cur_y, x0 + blok_w, cur_y)

        # Ara Toplam satırı
        if cur_y + row_h + 0.8 > alt_sinir_y:
            sonraki_sutun_veya_sayfa()

        x0 = sutun_x_getir(aktif_sutun)
        pdf.set_xy(x0, cur_y + 0.2)
        pdf.set_font(font_adi, "B", 6.4 if is_a4 else 5.3)
        pdf.set_text_color(15, 23, 42)

        if has_barkod:
            sol_w = ic_widths[0] + ic_widths[1]
            pdf.cell(sol_w, row_h + 0.3, tr_temizle(f"Ara Toplam ({len(satirlar)} Top)"), border=0, align="L")
            pdf.cell(ic_widths[2], row_h + 0.3, f"{grup_mt:.2f}", border=0, align="R")
            pdf.cell(ic_widths[3], row_h + 0.3, f"{grup_kg:.2f}", border=0, align="R")
        else:
            pdf.cell(ic_widths[0], row_h + 0.3, tr_temizle(f"Ara Top ({len(satirlar)})"), border=0, align="L")
            pdf.cell(ic_widths[1], row_h + 0.3, f"{grup_mt:.2f}", border=0, align="R")
            pdf.cell(ic_widths[2], row_h + 0.3, f"{grup_kg:.2f}", border=0, align="R")

        cur_y += row_h + 0.6
        pdf.set_draw_color(100, 116, 139)
        pdf.set_line_width(0.25)
        pdf.line(x0, cur_y, x0 + blok_w, cur_y)
        cur_y += 2.2
        sutun_max_y[aktif_sutun] = max(sutun_max_y[aktif_sutun], cur_y)

    # Alt Kumaş Toplamı ve Genel Toplam bölümü
    en_alt_y = max(sutun_max_y) + 1.5
    kalite_gruplari = list(df_work.groupby("_kalite", sort=False))
    tahmini_ozet_yukseklik = 8.0 + (len(kalite_gruplari) * 4.5) + 9.0

    if en_alt_y + tahmini_ozet_yukseklik > alt_sinir_y:
        pdf.add_page()
        en_alt_y = sayfa_ust_bilgi_ciz(ilk_sayfa=False) + 2.0

    pdf.set_xy(margin_x, en_alt_y)
    pdf.set_font(font_adi, "B", 8.5 if is_a4 else 7.0)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(icerik_w, 4.5, tr_temizle("Kumaş Toplamı"), ln=True, align="L")

    pdf.set_font(font_adi, "", 8.0 if is_a4 else 6.6)
    for kal_adi, grp in kalite_gruplari:
        pdf.set_x(margin_x)
        pdf.cell(
            icerik_w,
            4.2,
            tr_temizle(f"• {kal_adi}: {len(grp)} Top  |  {grp['_mt'].sum():.2f} mt  |  {grp['_kg'].sum():.2f} kg"),
            ln=True,
            align="L",
        )

    cizgi_son_y = pdf.get_y() + 1.2
    pdf.set_draw_color(120, 120, 120)
    pdf.set_line_width(0.25)
    pdf.line(margin_x, cizgi_son_y, margin_x + icerik_w, cizgi_son_y)

    pdf.set_xy(margin_x, cizgi_son_y + 1.5)
    pdf.set_font(font_adi, "B", 10.0 if is_a4 else 8.2)
    pdf.set_text_color(15, 23, 42)
    toplam_top_sayisi = len(df_work)
    genel_mt = float(df_work["_mt"].sum())
    genel_kg = float(df_work["_kg"].sum())
    pdf.cell(
        icerik_w,
        5.2,
        tr_temizle(f"GENEL TOPLAM:  {toplam_top_sayisi} Top  |  {genel_mt:.2f} mt  |  {genel_kg:.2f} kg"),
        ln=True,
        align="R",
    )

    return bytes(pdf.output())


def pdf_zarf_olustur(ambar_adi, firma_adi, adres_metni, telefon_metni, top_sayisi, telefon_ekle=False, aciklama_metni=""):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    # Zarf Boyutu: 11,5 cm (115 mm) yükseklik x 16,0 cm (160 mm) genişlik (Yatay)
    zarf_yukseklik = 115
    zarf_genislik = 160
    pdf = FPDF(orientation="L", unit="mm", format=(zarf_yukseklik, zarf_genislik))
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    font_adi = "Helvetica"
    tr_temizle = _latin1_guvenli_metin
    if font_path:
        try:
            pdf.add_font("TrFont", "", font_path)
            pdf.add_font("TrFont", "B", font_bold_path or font_path)
            font_adi = "TrFont"
            tr_temizle = lambda s: str(s or "")
        except Exception:
            font_adi = "Helvetica"
            tr_temizle = _latin1_guvenli_metin

    # Sol üst: Ambar / Nakliyeci Adı
    pdf.set_xy(9, 9)
    ambar_temiz = str(ambar_adi or "").strip()
    pdf.set_font(font_adi, "B", 11.5)
    pdf.multi_cell(72, 5.4, tr_temizle(ambar_temiz.upper()), align="L")

    # Sağ orta: Alıcı Firma & Adres Bilgileri
    sag_blok_x = 66
    sag_blok_w = zarf_genislik - sag_blok_x - 8  # 86 mm
    pdf.set_xy(sag_blok_x, 32)
    pdf.set_font(font_adi, "B", 13.0)
    pdf.multi_cell(sag_blok_w, 6.0, tr_temizle(str(firma_adi or "").strip().upper()), align="L")

    detay_satirlari = []
    if str(adres_metni or "").strip():
        detay_satirlari.append(str(adres_metni).strip())
    if telefon_ekle and str(telefon_metni or "").strip():
        detay_satirlari.append(f"Tel: {str(telefon_metni).strip()}")

    if detay_satirlari:
        pdf.ln(1.0)
        pdf.set_x(sag_blok_x)
        pdf.set_font(font_adi, "", 8.8)
        pdf.multi_cell(sag_blok_w, 4.4, tr_temizle("\n".join(detay_satirlari)), align="L")

    # İsteğe Bağlı Açıklama / Not Alanı (Toplam kutusunun hemen üstünde)
    aciklama_temiz = " ".join(str(aciklama_metni or "").strip().split())
    if aciklama_temiz:
        pdf.set_xy(12, 82)
        pdf.set_font(font_adi, "B", 8.5)
        pdf.multi_cell(zarf_genislik - 24, 4.2, tr_temizle(f"Not: {aciklama_temiz}"), align="C")

    # Alt orta: Toplam Top Kutusu (160 mm genişliğe ortalı)
    kutu_w = 68
    kutu_x = (zarf_genislik - kutu_w) / 2
    pdf.set_draw_color(60, 60, 60)
    pdf.set_line_width(0.4)
    pdf.set_xy(kutu_x, 95)
    pdf.set_font(font_adi, "B", 12)
    pdf.cell(kutu_w, 9.5, tr_temizle(f"TOPLAM: {int(top_sayisi)} TOP"), border=1, align="C")

    return bytes(pdf.output())


def stok_katalog_gorseli_olustur(hazir_stok_ozet_df):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()

    def yukle_font(boyut, kalin=False):
        yol = (font_bold_path if kalin else font_path) or font_path
        if yol and os.path.exists(yol):
            try:
                return ImageFont.truetype(yol, boyut)
            except Exception:
                pass
        return ImageFont.load_default()

    f_baslik = yukle_font(34, kalin=True)
    f_alt_baslik = yukle_font(20, kalin=False)
    f_kalite = yukle_font(24, kalin=True)
    f_kolon = yukle_font(18, kalin=True)
    f_satir = yukle_font(19, kalin=False)
    f_satir_bold = yukle_font(19, kalin=True)
    f_ozet = yukle_font(21, kalin=True)

    df = hazir_stok_ozet_df.copy()
    df["kalite_ad"] = df["kalite_ad"].fillna("Diğer Kumaşlar").astype(str)
    df["renk_no"] = df["renk_no"].fillna("-").astype(str)
    df["renk_adi"] = df["renk_adi"].fillna("").astype(str)

    kalite_gruplari = list(df.groupby("kalite_ad", sort=False))
    toplam_satir = len(df)
    toplam_grup = len(kalite_gruplari)

    genislik = 1080
    yukseklik = max(560, 260 + (toplam_grup * 96) + (toplam_satir * 46) + 120)

    img = Image.new("RGB", (genislik, yukseklik), color=(248, 250, 252))
    draw = ImageDraw.Draw(img)

    # Üst Lacivert Bant
    draw.rectangle([(0, 0), (genislik, 155)], fill=(15, 23, 42))
    logo_path = sabit_logo_yol_getir()
    sol_x = 44
    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            oran = 95 / float(logo.height)
            yeni_w = int(logo.width * oran)
            logo = logo.resize((yeni_w, 95))
            img.paste(logo, (44, 30), logo)
            sol_x = 44 + yeni_w + 24
        except Exception:
            pass

    tarih_bugun = datetime.now().strftime("%d.%m.%Y")
    draw.text((sol_x, 36), "HACCAR TEKSTİL — HAZIR STOK LİSTESİ", fill=(255, 255, 255), font=f_baslik)
    draw.text((sol_x, 86), f"Güncel Depo Durumu  |  Tarih: {tarih_bugun}", fill=(148, 163, 184), font=f_alt_baslik)

    y = 185
    pad_x = 44
    kutu_w = genislik - (pad_x * 2)

    for kal_ad, grp in kalite_gruplari:
        grp_top = int(grp["Top"].sum())
        grp_mt = float(grp["Metre"].sum())

        # Kalite Başlık Şeridi
        draw.rounded_rectangle([(pad_x, y), (pad_x + kutu_w, y + 48)], radius=8, fill=(30, 41, 59))
        draw.text((pad_x + 18, y + 10), f"{kal_ad.upper()}", fill=(255, 255, 255), font=f_kalite)
        ozet_sag = f"{grp_top} Top  |  {grp_mt:,.2f} mt"
        draw.text((pad_x + kutu_w - 310, y + 12), ozet_sag, fill=(125, 211, 252), font=f_kolon)
        y += 54

        # Alt Kolon Başlığı
        draw.rectangle([(pad_x, y), (pad_x + kutu_w, y + 36)], fill=(226, 232, 240))
        draw.text((pad_x + 18, y + 7), "Renk Kodu", fill=(51, 65, 85), font=f_kolon)
        draw.text((pad_x + 210, y + 7), "Renk Adı", fill=(51, 65, 85), font=f_kolon)
        draw.text((pad_x + 630, y + 7), "Top", fill=(51, 65, 85), font=f_kolon)
        draw.text((pad_x + 760, y + 7), "Hazır Metre", fill=(51, 65, 85), font=f_kolon)
        y += 38

        for idx, (_, r) in enumerate(grp.iterrows()):
            bg = (255, 255, 255) if idx % 2 == 0 else (241, 245, 249)
            draw.rectangle([(pad_x, y), (pad_x + kutu_w, y + 42)], fill=bg, outline=(226, 232, 240))
            draw.text((pad_x + 18, y + 9), str(r["renk_no"]), fill=(15, 23, 42), font=f_satir_bold)
            draw.text((pad_x + 210, y + 9), str(r["renk_adi"])[:28], fill=(51, 65, 85), font=f_satir)
            draw.text((pad_x + 630, y + 9), f"{int(r['Top'])} Top", fill=(15, 23, 42), font=f_satir)
            draw.text((pad_x + 760, y + 9), f"{float(r['Metre']):,.2f} mt", fill=(15, 118, 110), font=f_satir_bold)
            y += 42

        y += 18

    # Alt Genel Toplam Bandı
    genel_top = int(df["Top"].sum())
    genel_mt = float(df["Metre"].sum())
    draw.rounded_rectangle([(pad_x, y + 6), (pad_x + kutu_w, y + 64)], radius=10, fill=(15, 118, 110))
    draw.text(
        (pad_x + 24, y + 20),
        f"GENEL TOPLAM HAZIR STOK:   {genel_top} TOP   |   {genel_mt:,.2f} METRE",
        fill=(255, 255, 255),
        font=f_ozet,
    )

    son_yukseklik = y + 92
    img_kirpilmis = img.crop((0, 0, genislik, son_yukseklik))
    buf = io.BytesIO()
    img_kirpilmis.save(buf, format="PNG")
    return buf.getvalue()


def _anahtar_sec(benzersiz_key=None, key_suffix=None, varsayilan="btn_default"):
    ham = benzersiz_key or key_suffix or varsayilan
    return "".join(c if c.isalnum() or c == "_" else "_" for c in str(ham))


def pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi, benzersiz_key=None, key_suffix=None, buton_etiketi="🖨️ PDF Önizle"):
    anahtar = _anahtar_sec(benzersiz_key, key_suffix, "pdf_ac")
    b64 = base64.b64encode(pdf_bytes).decode("utf-8")
    html_kod = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{ background: transparent; overflow: hidden; }}
      button {{
        width: 100%;
        height: 38.4px;
        background-color: #1e293b;
        color: #ffffff;
        border: 1px solid #1e293b;
        border-radius: 8px;
        font-size: 14px;
        font-weight: 500;
        cursor: pointer;
        font-family: "Source Sans Pro", sans-serif;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        transition: background-color 0.15s;
      }}
      button:hover {{ background-color: #334155; }}
    </style>
    </head>
    <body>
      <button id="btn_{anahtar}">{buton_etiketi}</button>
      <script>
        document.getElementById("btn_{anahtar}").onclick = function() {{
          const byteChars = atob("{b64}");
          const byteNumbers = new Array(byteChars.length);
          for (let i = 0; i < byteChars.length; i++) {{
            byteNumbers[i] = byteChars.charCodeAt(i);
          }}
          const blob = new Blob([new Uint8Array(byteNumbers)], {{ type: "application/pdf" }});
          const url = URL.createObjectURL(blob);
          const win = window.open(url, "_blank");
          if (!win) {{
            const a = document.createElement("a");
            a.href = url;
            a.download = "{dosya_adi}";
            a.click();
          }}
        }};
      </script>
    </body>
    </html>
    """
    components.html(html_kod, height=40)


def zarf_yazdir_butonu_ciz(pdf_bytes, dosya_adi, buton_etiketi="✉️ Zarf Yazdır", benzersiz_key=None, key_suffix=None):
    anahtar = _anahtar_sec(benzersiz_key, key_suffix, "zarf_yazdir")
    b64 = base64.b64encode(pdf_bytes).decode("utf-8")
    html_kod = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{ background: transparent; overflow: hidden; }}
      button {{
        width: 100%;
        height: 38.4px;
        background-color: #0f766e;
        color: #ffffff;
        border: 1px solid #0f766e;
        border-radius: 8px;
        font-size: 14px;
        font-weight: 500;
        cursor: pointer;
        font-family: "Source Sans Pro", sans-serif;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        transition: background-color 0.15s;
      }}
      button:hover {{ background-color: #115e59; }}
    </style>
    </head>
    <body>
      <button id="btn_{anahtar}">{buton_etiketi}</button>
      <iframe id="print_frame_{anahtar}" style="position:fixed; right:0; bottom:0; width:0; height:0; border:0; visibility:hidden;"></iframe>
      <script>
        document.getElementById("btn_{anahtar}").onclick = function() {{
          const byteChars = atob("{b64}");
          const byteNumbers = new Array(byteChars.length);
          for (let i = 0; i < byteChars.length; i++) {{
            byteNumbers[i] = byteChars.charCodeAt(i);
          }}
          const blob = new Blob([new Uint8Array(byteNumbers)], {{ type: "application/pdf" }});
          const url = URL.createObjectURL(blob);
          const iframe = document.getElementById("print_frame_{anahtar}");
          iframe.onload = function() {{
            setTimeout(function() {{
              try {{
                iframe.contentWindow.focus();
                iframe.contentWindow.print();
              }} catch (e) {{
                window.open(url, "_blank");
              }}
            }}, 150);
          }};
          iframe.src = url;
        }};
      </script>
    </body>
    </html>
    """
    components.html(html_kod, height=40)


def whatsapp_pdf_gonder_butonu_ciz(pdf_bytes, dosya_adi, firma_adi, telefon, buton_etiketi="📲 WhatsApp", benzersiz_key=None, key_suffix=None):
    anahtar = _anahtar_sec(benzersiz_key, key_suffix, "wa_pdf")
    b64 = base64.b64encode(pdf_bytes).decode("utf-8")
    wa_tel = telefon_whatsapp_formatla(telefon)
    mesaj = f"Sayın {firma_adi}, Haccar Tekstil sevkiyat çeki listeniz ektedir."
    mesaj_enc = mesaj.replace('"', '\\"')
    wa_url = f"https://wa.me/{wa_tel}?text=" if wa_tel else "https://wa.me/?text="

    html_kod = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{ background: transparent; overflow: hidden; }}
      button {{
        width: 100%;
        height: 38.4px;
        background-color: #16a34a;
        color: #ffffff;
        border: 1px solid #16a34a;
        border-radius: 8px;
        font-size: 14px;
        font-weight: 500;
        cursor: pointer;
        font-family: "Source Sans Pro", sans-serif;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        transition: background-color 0.15s;
      }}
      button:hover {{ background-color: #15803d; }}
    </style>
    </head>
    <body>
      <button id="btn_{anahtar}">{buton_etiketi}</button>
      <script>
        document.getElementById("btn_{anahtar}").onclick = async function() {{
          const byteChars = atob("{b64}");
          const byteNumbers = new Array(byteChars.length);
          for (let i = 0; i < byteChars.length; i++) {{
            byteNumbers[i] = byteChars.charCodeAt(i);
          }}
          const blob = new Blob([new Uint8Array(byteNumbers)], {{ type: "application/pdf" }});
          const file = new File([blob], "{dosya_adi}", {{ type: "application/pdf" }});

          if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{
              await navigator.share({{
                files: [file],
                title: "{dosya_adi}",
                text: "{mesaj_enc}"
              }});
              return;
            }} catch (err) {{}}
          }}

          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = "{dosya_adi}";
          a.click();

          const hedef = "{wa_url}" + encodeURIComponent("{mesaj_enc}");
          window.open(hedef, "_blank");
        }};
      </script>
    </body>
    </html>
    """
    components.html(html_kod, height=40)


def whatsapp_gorsel_gonder_butonu_ciz(png_bytes, dosya_adi, buton_etiketi="📲 WhatsApp ile Gönder", benzersiz_key=None, key_suffix=None):
    anahtar = _anahtar_sec(benzersiz_key, key_suffix, "wa_img")
    b64 = base64.b64encode(png_bytes).decode("utf-8")
    mesaj = "Haccar Tekstil güncel hazır stok listemiz ektedir."
    mesaj_enc = mesaj.replace('"', '\\"')

    html_kod = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <style>
      * {{ box-sizing: border-box; margin: 0; padding: 0; }}
      body {{ background: transparent; overflow: hidden; }}
      button {{
        width: 100%;
        height: 38.4px;
        background-color: #16a34a;
        color: #ffffff;
        border: 1px solid #16a34a;
        border-radius: 8px;
        font-size: 14px;
        font-weight: 500;
        cursor: pointer;
        font-family: "Source Sans Pro", sans-serif;
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        transition: background-color 0.15s;
      }}
      button:hover {{ background-color: #15803d; }}
    </style>
    </head>
    <body>
      <button id="btn_{anahtar}">{buton_etiketi}</button>
      <script>
        document.getElementById("btn_{anahtar}").onclick = async function() {{
          const byteChars = atob("{b64}");
          const byteNumbers = new Array(byteChars.length);
          for (let i = 0; i < byteChars.length; i++) {{
            byteNumbers[i] = byteChars.charCodeAt(i);
          }}
          const blob = new Blob([new Uint8Array(byteNumbers)], {{ type: "image/png" }});
          const file = new File([blob], "{dosya_adi}", {{ type: "image/png" }});

          if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{
              await navigator.share({{
                files: [file],
                title: "{dosya_adi}",
                text: "{mesaj_enc}"
              }});
              return;
            }} catch (err) {{}}
          }}

          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = "{dosya_adi}";
          a.click();

          const hedef = "https://wa.me/?text=" + encodeURIComponent("{mesaj_enc}");
          window.open(hedef, "_blank");
        }};
      </script>
    </body>
    </html>
    """
    components.html(html_kod, height=40)
