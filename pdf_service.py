def pdf_zarf_olustur(ambar_adi, firma_adi, adres_metni, telefon_metni, top_sayisi, telefon_ekle=False, aciklama_metni=""):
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
