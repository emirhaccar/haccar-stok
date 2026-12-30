import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
from datetime import datetime
import io
import json
import os
import base64
import urllib.request
from PIL import Image, ImageDraw, ImageFont
from fpdf import FPDF

from utils import barkod_temizle, telefon_whatsapp_formatla


@st.cache_resource
def font_hazirla():
    font_yolu = "DejaVuSans.ttf"
    if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
        return font_yolu
    kaynaklar = [
        "https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans.ttf",
        "https://unpkg.com/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans.ttf",
        "https://raw.githubusercontent.com/matplotlib/matplotlib/main/lib/matplotlib/mpl-data/fonts/ttf/DejaVuSans.ttf",
    ]
    for url in kaynaklar:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp, open(font_yolu, "wb") as f:
                f.write(resp.read())
            if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
                return font_yolu
        except Exception:
            continue
    return None


@st.cache_resource
def font_bold_hazirla():
    font_yolu = "DejaVuSans-Bold.ttf"
    if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
        return font_yolu
    kaynaklar = [
        "https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans-Bold.ttf",
        "https://unpkg.com/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans-Bold.ttf",
        "https://raw.githubusercontent.com/matplotlib/matplotlib/main/lib/matplotlib/mpl-data/fonts/ttf/DejaVuSans-Bold.ttf",
    ]
    for url in kaynaklar:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp, open(font_yolu, "wb") as f:
                f.write(resp.read())
            if os.path.exists(font_yolu) and os.path.getsize(font_yolu) > 10000:
                return font_yolu
        except Exception:
            continue
    return font_hazirla()


def sabit_logo_yol_getir():
    uygulama_dizini = os.path.dirname(os.path.abspath(__file__))
    aranacak_dizinler = [uygulama_dizini, os.getcwd(), "."]
    aday_isimler = ["logo.jpg", "logo.png", "logo.jpeg", "LOGO.jpg", "LOGO.png", "LOGO.jpeg"]

    for dizin in aranacak_dizinler:
        if not os.path.isdir(dizin):
            continue
        mevcut_dosyalar = os.listdir(dizin)
        for aday in aday_isimler:
            if aday in mevcut_dosyalar:
                return os.path.join(dizin, aday)
        for f_name in mevcut_dosyalar:
            if f_name.lower().startswith("logo.") and f_name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                return os.path.join(dizin, f_name)
    return None


def sabit_logo_stream_getir():
    bulunan_yol = sabit_logo_yol_getir()
    if not bulunan_yol or not os.path.exists(bulunan_yol):
        return None
    try:
        img = Image.open(bulunan_yol)
        if img.mode in ("RGBA", "P", "LA"):
            arka_plan = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            arka_plan.paste(img, mask=img.split()[-1])
            img = arka_plan
        elif img.mode != "RGB":
            img = img.convert("RGB")

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        buf.seek(0)
        return buf
    except Exception:
        return None


def sigan_hucre_yaz(pdf, font_adi, genislik, yukseklik, metin, hiza="L", border=0, baz_boyut=6.8, min_boyut=3.2, stil="", fill=False):
    s = str(metin)
    boyut = baz_boyut
    pdf.set_font(font_adi, stil, boyut)
    hedef_genislik = genislik - 0.6
    while boyut > min_boyut and pdf.get_string_width(s) > hedef_genislik:
        boyut -= 0.25
        pdf.set_font(font_adi, stil, boyut)
    pdf.cell(genislik, yukseklik, s, border=border, align=hiza, fill=fill)


def pdf_zarf_olustur(ambar_adi, firma_adi, adres_metni, telefon_metni, top_sayisi, telefon_ekle=False):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    # Zarf Boyutu: 11,5 cm (115 mm) yükseklik x 16,0 cm (160 mm) genişlik (Yatay)
    zarf_yukseklik = 115
    zarf_genislik = 160
    pdf = FPDF(orientation="L", unit="mm", format=(zarf_yukseklik, zarf_genislik))
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_bold_path or font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    # Sol üst: Ambar / Nakliyeci Adı
    pdf.set_xy(9, 9)
    ambar_temiz = str(ambar_adi or "").strip()
    pdf.set_font(font_adi, "B", 11.5)
    pdf.multi_cell(72, 5.4, tr_temizle(ambar_temiz.upper()), align="L")

    # Sağ orta: Alıcı Firma & Adres Bilgileri
    sag_blok_x = 66
    sag_blok_w = zarf_genislik - sag_blok_x - 8  # 86 mm
    pdf.set_xy(sag_blok_x, 35)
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

    # Alt orta: Toplam Top Kutusu (160 mm genişliğe ortalı)
    kutu_w = 68
    kutu_x = (zarf_genislik - kutu_w) / 2
    pdf.set_draw_color(60, 60, 60)
    pdf.set_line_width(0.4)
    pdf.set_xy(kutu_x, 95)
    pdf.set_font(font_adi, "B", 12)
    pdf.cell(kutu_w, 9.5, tr_temizle(f"TOPLAM: {int(top_sayisi)} TOP"), border=1, align="C")

    return bytes(pdf.output())


def zarf_yazdir_butonu_ciz(pdf_bytes, dosya_adi, etiket="✉️ Zarf Yazdır", key_suffix="zarf"):
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#0d6efd; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#0b5ed7; }}
    </style></head><body>
    <button id="zarfBtn_{key_suffix}">{etiket}</button>
    <script>
    document.getElementById('zarfBtn_{key_suffix}').addEventListener('click', () => {{
        const bc = atob('{b64_pdf}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const url = URL.createObjectURL(new Blob([new Uint8Array(bn)], {{ type: 'application/pdf' }}));
        const w = window.open(url, '_blank');
        if (!w) {{ const a = document.createElement('a'); a.href = url; a.target = '_blank'; a.download = {guvenli_dosya}; a.click(); }}
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)


def ceki_kayitlari_olustur(kalemler_df):
    calisma_df = kalemler_df.copy()
    calisma_df["_kalite"] = calisma_df["Kalite Adı"].astype(str).str.strip()
    calisma_df["_renk_no"] = calisma_df["Renk No"].astype(str).str.strip()
    calisma_df["_renk_adi"] = calisma_df["Renk Adı"].astype(str).str.strip() if "Renk Adı" in calisma_df.columns else ""
    calisma_df["_barkod"] = calisma_df["Barkod"].apply(barkod_temizle) if "Barkod" in calisma_df.columns else ""
    calisma_df["_mt"] = pd.to_numeric(calisma_df["Metre (mt)"], errors="coerce").fillna(0.0)
    calisma_df["_kg"] = pd.to_numeric(calisma_df["Kilo (kg)"], errors="coerce").fillna(0.0)

    kayitlar = []
    global_top_sayaci = 0

    for (kalite_grp, renk_no_grp, renk_adi_grp), grp in calisma_df.groupby(["_kalite", "_renk_no", "_renk_adi"], sort=False):
        renk_tam = f"{renk_no_grp} {renk_adi_grp}".strip() if renk_adi_grp else renk_no_grp
        grup_baslik = f"{kalite_grp} — {renk_tam}".strip(" —")
        kayitlar.append({
            "tip": "grup_baslik",
            "baslik": grup_baslik,
        })
        for _, row in grp.iterrows():
            global_top_sayaci += 1
            b_kod = str(row["_barkod"]).strip() if row["_barkod"] else ""
            kayitlar.append({
                "tip": "top",
                "no": str(global_top_sayaci),
                "barkod": b_kod,
                "mt": f"{row['_mt']:.2f}",
                "kg": f"{row['_kg']:.2f}",
            })
        kayitlar.append({
            "tip": "ara_toplam",
            "etiket": f"{len(grp)} Top",
            "mt": f"{grp['_mt'].sum():.2f}",
            "kg": f"{grp['_kg'].sum():.2f}",
        })

    return kayitlar, global_top_sayaci


def pdf_olustur_a5(kalemler_df, fis_no, firma, tarih):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    pdf = FPDF(orientation="P", unit="mm", format="A5")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_bold_path or font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    def antet_ciz():
        logo_buf = sabit_logo_stream_getir()
        if logo_buf is not None:
            pdf.image(logo_buf, x=4, y=4, w=28)
        else:
            pdf.set_xy(4, 5.5)
            pdf.set_font(font_adi, "B", 10)
            pdf.cell(65, 5, tr_temizle("HACCAR TEKSTİL"), ln=False, align="L")

        pdf.set_xy(74, 4.5)
        pdf.set_font(font_adi, "B", 9.5)
        pdf.cell(70, 4.5, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")
        pdf.set_x(74)
        pdf.set_font(font_adi, "", 7.0)
        pdf.cell(70, 3.8, tr_temizle(f"Fiş No: {fis_no}  |  Tarih: {tarih}"), ln=True, align="R")

        pdf.set_draw_color(175, 175, 175)
        pdf.set_xy(4, 15.2)
        sigan_hucre_yaz(
            pdf, font_adi, 140, 6.2,
            tr_temizle(f"Müşteri / Firma: {str(firma).strip().upper()}"),
            hiza="L", border="B", baz_boyut=10.5, min_boyut=7.5, stil="B"
        )

    antet_ciz()

    blok_x_koordinatlari = [4.0, 51.25, 98.5]
    kolon_genislikleri = [5.5, 17.0, 12.0, 11.0]
    blok_toplam_w = sum(kolon_genislikleri)
    kolon_basliklari = ["No", "Barkod", "Mt", "Kg"]
    kolon_hizalari = ["C", "C", "R", "R"]
    satir_yuksekligi = 4.4
    baslik_yuksekligi = 4.8
    blok_satir_kapasitesi = 34

    def blok_basligi_ciz(x_pos, y_pos):
        pdf.set_xy(x_pos, y_pos)
        pdf.set_draw_color(110, 110, 110)
        pdf.set_font(font_adi, "B", 6.0)
        for i in range(4):
            pdf.cell(kolon_genislikleri[i], baslik_yuksekligi, tr_temizle(kolon_basliklari[i]), border="TB", align=kolon_hizalari[i])

    kayitlar, toplam_top = ceki_kayitlari_olustur(kalemler_df)
    toplam_satir_adedi = len(kayitlar)
    sayfa_basi_kapasite = blok_satir_kapasitesi * 3
    tablo_ust_y = 22.8
    son_y = tablo_ust_y + baslik_yuksekligi

    for sayfa_baslangic in range(0, max(toplam_satir_adedi, 1), sayfa_basi_kapasite):
        if sayfa_baslangic > 0:
            pdf.add_page()
            antet_ciz()

        sayfa_dilimi = kayitlar[sayfa_baslangic: sayfa_baslangic + sayfa_basi_kapasite]
        dilim_adedi = len(sayfa_dilimi)
        gereken_blok = max(1, min(3, (dilim_adedi + blok_satir_kapasitesi - 1) // blok_satir_kapasitesi))
        for b_idx in range(gereken_blok):
            blok_basligi_ciz(blok_x_koordinatlari[b_idx], tablo_ust_y)

        max_satir_bu_sayfada = 0
        for i, item in enumerate(sayfa_dilimi):
            blok_no = i // blok_satir_kapasitesi
            satir_no = i % blok_satir_kapasitesi
            max_satir_bu_sayfada = max(max_satir_bu_sayfada, satir_no + 1)

            x_cur = blok_x_koordinatlari[blok_no]
            y_cur = tablo_ust_y + baslik_yuksekligi + (satir_no * satir_yuksekligi)
            pdf.set_xy(x_cur, y_cur)

            if item["tip"] == "grup_baslik":
                pdf.set_fill_color(232, 236, 242)
                pdf.set_draw_color(130, 130, 130)
                sigan_hucre_yaz(pdf, font_adi, blok_toplam_w, satir_yuksekligi, tr_temizle(item["baslik"]), hiza="L", border="TB", baz_boyut=6.1, min_boyut=3.5, stil="B", fill=True)
            elif item["tip"] == "top":
                pdf.set_draw_color(232, 232, 232)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[0], satir_yuksekligi, tr_temizle(item["no"]), hiza="C", border="B", baz_boyut=5.9, min_boyut=3.4)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[1], satir_yuksekligi, tr_temizle(item["barkod"]), hiza="C", border="B", baz_boyut=5.7, min_boyut=3.0)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="B", baz_boyut=5.9, min_boyut=3.4)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="B", baz_boyut=5.9, min_boyut=3.4)
            else:
                pdf.set_fill_color(244, 245, 247)
                pdf.set_draw_color(145, 145, 145)
                etiket_w = kolon_genislikleri[0] + kolon_genislikleri[1]
                sigan_hucre_yaz(pdf, font_adi, etiket_w, satir_yuksekligi, tr_temizle(f"Ara Toplam ({item['etiket']})"), hiza="L", border="TB", baz_boyut=5.4, min_boyut=3.2, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="TB", baz_boyut=5.8, min_boyut=3.4, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="TB", baz_boyut=5.8, min_boyut=3.4, stil="B", fill=True)

        son_y = tablo_ust_y + baslik_yuksekligi + (max_satir_bu_sayfada * satir_yuksekligi) + 2.5

    grup = kalemler_df.groupby("Kalite Adı", as_index=False).agg(Top_Sayisi=("Metre (mt)", "count"), Toplam_Mt=("Metre (mt)", "sum"), Toplam_Kg=("Kilo (kg)", "sum"))
    if son_y + 11 + (len(grup) * 4.0) > 205:
        pdf.add_page()
        antet_ciz()
        son_y = 23.5

    pdf.set_draw_color(140, 140, 140)
    pdf.set_xy(4, son_y)
    pdf.set_font(font_adi, "B", 7.4)
    pdf.cell(140, 4.2, tr_temizle("Kumaş Toplamı"), ln=True)
    pdf.set_font(font_adi, "", 7.0)
    for _, g in grup.iterrows():
        pdf.set_x(4)
        pdf.cell(140, 3.9, tr_temizle(f"• {g['Kalite Adı']}:  {int(g['Top_Sayisi'])} Top  |  {g['Toplam_Mt']:.2f} mt  |  {g['Toplam_Kg']:.2f} kg"), ln=True)

    pdf.ln(0.8)
    pdf.set_x(4)
    pdf.set_font(font_adi, "B", 8.2)
    pdf.cell(140, 5.5, tr_temizle(f"GENEL TOPLAM:  {toplam_top} Top  |  {kalemler_df['Metre (mt)'].sum():.2f} mt  |  {kalemler_df['Kilo (kg)'].sum():.2f} kg"), border="T", ln=True, align="R")

    return bytes(pdf.output())


def pdf_olustur_a4(kalemler_df, fis_no, firma, tarih):
    font_path = font_hazirla()
    font_bold_path = font_bold_hazirla()
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    if font_path:
        pdf.add_font("DejaVu", "", font_path)
        pdf.add_font("DejaVu", "B", font_bold_path or font_path)
        font_adi = "DejaVu"
        tr_temizle = lambda s: str(s)
    else:
        font_adi = "Helvetica"
        tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
        tr_temizle = lambda s: str(s).translate(tr_map)

    def antet_ciz():
        logo_buf = sabit_logo_stream_getir()
        if logo_buf is not None:
            pdf.image(logo_buf, x=6, y=6, w=40)
        else:
            pdf.set_xy(6, 8)
            pdf.set_font(font_adi, "B", 12)
            pdf.cell(90, 6, tr_temizle("HACCAR TEKSTİL"), ln=False, align="L")

        pdf.set_xy(110, 6.5)
        pdf.set_font(font_adi, "B", 12)
        pdf.cell(94, 5.5, tr_temizle("ÇEKİ LİSTESİ"), ln=True, align="R")
        pdf.set_x(110)
        pdf.set_font(font_adi, "", 8.2)
        pdf.cell(94, 4.5, tr_temizle(f"Fiş No: {fis_no}   |   Tarih: {tarih}"), ln=True, align="R")

        pdf.set_draw_color(180, 180, 180)
        pdf.set_xy(6, 21.5)
        sigan_hucre_yaz(
            pdf, font_adi, 198, 7.2,
            tr_temizle(f"Müşteri / Firma: {str(firma).strip().upper()}"),
            hiza="L", border="B", baz_boyut=12.5, min_boyut=8.5, stil="B"
        )

    antet_ciz()

    blok_x_koordinatlari = [6.0, 56.2, 106.4, 156.6]
    kolon_genislikleri = [6.0, 18.4, 12.0, 11.0]
    blok_toplam_w = sum(kolon_genislikleri)
    kolon_basliklari = ["No", "Barkod", "Mt", "Kg"]
    kolon_hizalari = ["C", "C", "R", "R"]
    satir_yuksekligi = 5.0
    baslik_yuksekligi = 5.4
    blok_satir_kapasitesi = 43

    def blok_basligi_ciz(x_pos, y_pos):
        pdf.set_xy(x_pos, y_pos)
        pdf.set_draw_color(110, 110, 110)
        pdf.set_font(font_adi, "B", 6.6)
        for i in range(4):
            pdf.cell(kolon_genislikleri[i], baslik_yuksekligi, tr_temizle(kolon_basliklari[i]), border="TB", align=kolon_hizalari[i])

    kayitlar, toplam_top = ceki_kayitlari_olustur(kalemler_df)
    toplam_satir_adedi = len(kayitlar)
    sayfa_basi_kapasite = blok_satir_kapasitesi * 4
    tablo_ust_y = 30.5
    son_y = tablo_ust_y + baslik_yuksekligi

    for sayfa_baslangic in range(0, max(toplam_satir_adedi, 1), sayfa_basi_kapasite):
        if sayfa_baslangic > 0:
            pdf.add_page()
            antet_ciz()

        sayfa_dilimi = kayitlar[sayfa_baslangic: sayfa_baslangic + sayfa_basi_kapasite]
        dilim_adedi = len(sayfa_dilimi)
        gereken_blok = max(1, min(4, (dilim_adedi + blok_satir_kapasitesi - 1) // blok_satir_kapasitesi))
        for b_idx in range(gereken_blok):
            blok_basligi_ciz(blok_x_koordinatlari[b_idx], tablo_ust_y)

        max_satir_bu_sayfada = 0
        for i, item in enumerate(sayfa_dilimi):
            blok_no = i // blok_satir_kapasitesi
            satir_no = i % blok_satir_kapasitesi
            max_satir_bu_sayfada = max(max_satir_bu_sayfada, satir_no + 1)

            x_cur = blok_x_koordinatlari[blok_no]
            y_cur = tablo_ust_y + baslik_yuksekligi + (satir_no * satir_yuksekligi)
            pdf.set_xy(x_cur, y_cur)

            if item["tip"] == "grup_baslik":
                pdf.set_fill_color(232, 236, 242)
                pdf.set_draw_color(130, 130, 130)
                sigan_hucre_yaz(pdf, font_adi, blok_toplam_w, satir_yuksekligi, tr_temizle(item["baslik"]), hiza="L", border="TB", baz_boyut=6.7, min_boyut=3.8, stil="B", fill=True)
            elif item["tip"] == "top":
                pdf.set_draw_color(232, 232, 232)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[0], satir_yuksekligi, tr_temizle(item["no"]), hiza="C", border="B", baz_boyut=6.5, min_boyut=3.8)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[1], satir_yuksekligi, tr_temizle(item["barkod"]), hiza="C", border="B", baz_boyut=6.2, min_boyut=3.2)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="B", baz_boyut=6.5, min_boyut=3.8)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="B", baz_boyut=6.5, min_boyut=3.8)
            else:
                pdf.set_fill_color(244, 245, 247)
                pdf.set_draw_color(145, 145, 145)
                etiket_w = kolon_genislikleri[0] + kolon_genislikleri[1]
                sigan_hucre_yaz(pdf, font_adi, etiket_w, satir_yuksekligi, tr_temizle(f"Ara Toplam ({item['etiket']})"), hiza="L", border="TB", baz_boyut=6.0, min_boyut=3.5, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[2], satir_yuksekligi, tr_temizle(item["mt"]), hiza="R", border="TB", baz_boyut=6.4, min_boyut=3.8, stil="B", fill=True)
                sigan_hucre_yaz(pdf, font_adi, kolon_genislikleri[3], satir_yuksekligi, tr_temizle(item["kg"]), hiza="R", border="TB", baz_boyut=6.4, min_boyut=3.8, stil="B", fill=True)

        son_y = tablo_ust_y + baslik_yuksekligi + (max_satir_bu_sayfada * satir_yuksekligi) + 4

    grup = kalemler_df.groupby("Kalite Adı", as_index=False).agg(Top_Sayisi=("Metre (mt)", "count"), Toplam_Mt=("Metre (mt)", "sum"), Toplam_Kg=("Kilo (kg)", "sum"))
    if son_y + 15 + (len(grup) * 5.0) > 290:
        pdf.add_page()
        antet_ciz()
        son_y = 31

    pdf.set_draw_color(140, 140, 140)
    pdf.set_xy(6, son_y)
    pdf.set_font(font_adi, "B", 8.5)
    pdf.cell(198, 5.5, tr_temizle("Kumaş Toplamı"), ln=True)
    pdf.set_font(font_adi, "", 8.0)
    for _, g in grup.iterrows():
        pdf.set_x(6)
        pdf.cell(198, 4.8, tr_temizle(f"• {g['Kalite Adı']}:  {int(g['Top_Sayisi'])} Top  |  {g['Toplam_Mt']:.2f} mt  |  {g['Toplam_Kg']:.2f} kg"), ln=True)

    pdf.ln(1.2)
    pdf.set_x(6)
    pdf.set_font(font_adi, "B", 9.5)
    pdf.cell(198, 6.8, tr_temizle(f"GENEL TOPLAM:  {toplam_top} Top  |  {kalemler_df['Metre (mt)'].sum():.2f} mt  |  {kalemler_df['Kilo (kg)'].sum():.2f} kg"), border="T", ln=True, align="R")

    return bytes(pdf.output())


def pdf_olustur(kalemler_df, fis_no, firma, tarih, format_tipi="A5"):
    if format_tipi == "A4":
        return pdf_olustur_a4(kalemler_df, fis_no, firma, tarih)
    return pdf_olustur_a5(kalemler_df, fis_no, firma, tarih)


def stok_katalog_gorseli_olustur(hazir_stok_df):
    font_reg_path = font_hazirla()
    font_bold_path = font_bold_hazirla()

    def yukle_font(yol, boyut):
        try:
            if yol and os.path.exists(yol):
                return ImageFont.truetype(yol, boyut)
        except Exception:
            pass
        return ImageFont.load_default()

    f_baslik = yukle_font(font_bold_path, 34)
    f_alt = yukle_font(font_reg_path, 21)
    f_grup = yukle_font(font_bold_path, 26)
    f_satir_bold = yukle_font(font_bold_path, 23)
    f_satir = yukle_font(font_reg_path, 22)
    f_ozet = yukle_font(font_bold_path, 24)

    genislik = 1080
    kenar_bosluk = 48
    ust_alan_h = 155
    alt_alan_h = 110

    gruplar = list(hazir_stok_df.groupby("kalite_ad", sort=True))
    toplam_satir = sum(len(g) for _, g in gruplar)
    toplam_grup = len(gruplar)

    yukseklik = max(480, ust_alan_h + (toplam_grup * 68) + (toplam_satir * 54) + alt_alan_h + 40)
    img = Image.new("RGB", (genislik, yukseklik), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    draw.rectangle([(0, 0), (genislik, 130)], fill=(18, 38, 68))

    logo_yol = sabit_logo_yol_getir()
    metin_x = kenar_bosluk
    if logo_yol and os.path.exists(logo_yol):
        try:
            logo_img = Image.open(logo_yol).convert("RGB")
            oran = 78 / float(logo_img.height)
            yeni_w = int(logo_img.width * oran)
            logo_img = logo_img.resize((yeni_w, 78), Image.Resampling.LANCZOS)
            img.paste(logo_img, (kenar_bosluk, 26))
            metin_x = kenar_bosluk + yeni_w + 24
        except Exception:
            pass

    tarih_bugun = datetime.now().strftime("%d.%m.%Y")
    draw.text((metin_x, 28), "HACCAR TEKSTİL — HAZIR STOK LİSTESİ", fill=(255, 255, 255), font=f_baslik)
    draw.text((metin_x, 76), f"Güncel Depo Durumu  |  Tarih: {tarih_bugun}", fill=(203, 213, 225), font=f_alt)

    y = ust_alan_h
    genel_top = 0
    genel_mt = 0.0

    for kalite_adi, grp in gruplar:
        kalite_mt = float(grp["Metre"].sum())
        kalite_top = int(grp["Top"].sum())
        genel_top += kalite_top
        genel_mt += kalite_mt

        draw.rounded_rectangle([(kenar_bosluk, y), (genislik - kenar_bosluk, y + 52)], radius=10, fill=(29, 78, 216))
        draw.text((kenar_bosluk + 20, y + 11), str(kalite_adi).upper(), fill=(255, 255, 255), font=f_grup)
        grup_ozet_txt = f"{kalite_mt:,.2f} mt  ({kalite_top} Top)".replace(",", "X").replace(".", ",").replace("X", ".")
        bbox_g = draw.textbbox((0, 0), grup_ozet_txt, font=f_satir_bold)
        gw = bbox_g[2] - bbox_g[0]
        draw.text((genislik - kenar_bosluk - 20 - gw, y + 13), grup_ozet_txt, fill=(219, 234, 254), font=f_satir_bold)
        y += 60

        for idx, (_, row) in enumerate(grp.iterrows()):
            bg_renk = (255, 255, 255) if idx % 2 == 0 else (241, 245, 249)
            draw.rectangle([(kenar_bosluk, y), (genislik - kenar_bosluk, y + 48)], fill=bg_renk, outline=(226, 232, 240))

            r_no = str(row["renk_no"]).strip()
            r_ad = str(row["renk_adi"]).strip()
            renk_etiket = f"{r_ad}  ({r_no})" if r_ad else f"Renk No: {r_no}"
            draw.text((kenar_bosluk + 22, y + 11), f"•  {renk_etiket}", fill=(15, 23, 42), font=f_satir)

            mt_val = float(row["Metre"])
            top_val = int(row["Top"])
            sag_metin = f"{mt_val:,.2f} mt".replace(",", "X").replace(".", ",").replace("X", ".") + f"  ({top_val} Top)"
            bbox_r = draw.textbbox((0, 0), sag_metin, font=f_satir_bold)
            rw = bbox_r[2] - bbox_r[0]
            draw.text((genislik - kenar_bosluk - 22 - rw, y + 11), sag_metin, fill=(15, 118, 110), font=f_satir_bold)
            y += 50

        y += 14

    draw.rounded_rectangle([(kenar_bosluk, y + 6), (genislik - kenar_bosluk, y + 72)], radius=12, fill=(15, 23, 42))
    genel_mt_str = f"{genel_mt:,.2f} mt".replace(",", "X").replace(".", ",").replace("X", ".")
    alt_metin = f"TOPLAM HAZIR STOK:   {genel_top} Top   |   {genel_mt_str}"
    draw.text((kenar_bosluk + 24, y + 23), alt_metin, fill=(255, 255, 255), font=f_ozet)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def whatsapp_gorsel_gonder_butonu_ciz(png_bytes, dosya_adi, buton_etiketi="📲 WhatsApp'tan Görsel Gönder", key_suffix="wa_img"):
    b64_img = base64.b64encode(png_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#25D366; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#20bd5a; }}
    </style></head><body>
    <button id="waImgBtn_{key_suffix}">{buton_etiketi}</button>
    <script>
    document.getElementById('waImgBtn_{key_suffix}').addEventListener('click', async () => {{
        const bc = atob('{b64_img}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const file = new File([new Uint8Array(bn)], {guvenli_dosya}, {{ type: 'image/png' }});
        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{ await navigator.share({{ title: 'Haccar Tekstil Hazır Stok Listesi', files: [file] }}); return; }}
            catch (err) {{ if (err.name === 'AbortError') return; }}
        }}
        const a = document.createElement('a'); a.href = URL.createObjectURL(file); a.download = {guvenli_dosya};
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
        window.open('https://web.whatsapp.com/', '_blank');
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)


def musteri_katalog_link_paylas_ciz():
    html_kod = """
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body { margin:0; padding:0; width:100%; font-family:-apple-system,sans-serif; background:transparent; }
        .row { display:flex; gap:8px; align-items:center; }
        input { flex:1; height:42px; border:1px solid #cbd5e1; border-radius:8px; padding:0 12px; font-size:13px; background:#f8fafc; color:#0f172a; }
        button { height:42px; padding:0 14px; border:none; border-radius:8px; font-size:13px; font-weight:600; cursor:pointer; color:#fff; white-space:nowrap; }
        #btnCopy { background:#0d6efd; }
        #btnWa { background:#25D366; }
        #msg { font-size:12px; color:#15803d; margin-top:4px; font-weight:600; }
    </style></head><body>
    <div class="row">
        <input id="linkBox" type="text" readonly />
        <button id="btnCopy" type="button">📋 Linki Kopyala</button>
        <button id="btnWa" type="button">📲 WhatsApp'tan At</button>
    </div>
    <div id="msg"></div>
    <script>
        const baseUrl = window.parent.location.origin + window.parent.location.pathname;
        const portalUrl = baseUrl + "?musteri=1";
        const box = document.getElementById("linkBox");
        const msg = document.getElementById("msg");
        box.value = portalUrl;

        document.getElementById("btnCopy").addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(portalUrl);
                msg.innerText = "✅ Müşteri kataloğu linki kopyalandı!";
            } catch (e) {
                box.select();
                document.execCommand("copy");
                msg.innerText = "✅ Link kopyalandı!";
            }
        });

        document.getElementById("btnWa").addEventListener("click", () => {
            const metin = encodeURIComponent("Merhaba, Haccar Tekstil güncel hazır stok kataloğumuzu incelemek için linke tıklayabilirsiniz:\\n" + portalUrl);
            window.open("https://wa.me/?text=" + metin, "_blank");
        });
    </script>
    </body></html>
    """
    components.html(html_kod, height=68)


def pdf_direkt_ac_butonu_ciz(pdf_bytes, dosya_adi, key_suffix="prev"):
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#fff; color:#31333F; border:1px solid rgba(49,51,63,0.2); border-radius:8px; font-size:14px; cursor:pointer; white-space:nowrap; }}
        button:hover {{ border-color:#ff4b4b; color:#ff4b4b; }}
    </style></head><body>
    <button id="prevBtn_{key_suffix}">👁️ Ön İzleme</button>
    <script>
    document.getElementById('prevBtn_{key_suffix}').addEventListener('click', () => {{
        const bc = atob('{b64_pdf}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const url = URL.createObjectURL(new Blob([new Uint8Array(bn)], {{ type: 'application/pdf' }}));
        const w = window.open(url, '_blank');
        if (!w) {{ const a = document.createElement('a'); a.href = url; a.target = '_blank'; a.download = {guvenli_dosya}; a.click(); }}
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)


def whatsapp_pdf_gonder_butonu_ciz(pdf_bytes, dosya_adi, firma_adi, telefon_raw, buton_etiketi="📲 WhatsApp", key_suffix="wa"):
    wa_numara = telefon_whatsapp_formatla(telefon_raw)
    b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
    guvenli_dosya = json.dumps(dosya_adi)
    guvenli_baslik = json.dumps(f"Çeki Listesi - {firma_adi}")
    wa_chat_url = f"https://wa.me/{wa_numara}" if wa_numara else "https://web.whatsapp.com/"

    html_kod = f"""
    <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        html, body {{ margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:transparent; font-family:-apple-system,sans-serif; }}
        button {{ width:100%; height:44px; background:#25D366; color:#fff; border:none; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; white-space:nowrap; }}
        button:hover {{ background:#20bd5a; }}
    </style></head><body>
    <button id="waBtn_{key_suffix}">{buton_etiketi}</button>
    <script>
    document.getElementById('waBtn_{key_suffix}').addEventListener('click', async () => {{
        const bc = atob('{b64_pdf}'); const bn = new Array(bc.length);
        for (let i = 0; i < bc.length; i++) bn[i] = bc.charCodeAt(i);
        const file = new File([new Uint8Array(bn)], {guvenli_dosya}, {{ type: 'application/pdf' }});
        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
            try {{ await navigator.share({{ title: {guvenli_baslik}, files: [file] }}); return; }}
            catch (err) {{ if (err.name === 'AbortError') return; }}
        }}
        const a = document.createElement('a'); a.href = URL.createObjectURL(file); a.download = {guvenli_dosya};
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
        window.open('{wa_chat_url}', '_blank');
    }});
    </script></body></html>
    """
    components.html(html_kod, height=44)
