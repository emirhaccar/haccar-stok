import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
import streamlit as st


def _secret_al(anahtarlar, varsayilan=""):
    for k in anahtarlar:
        if k in st.secrets and str(st.secrets[k]).strip():
            return str(st.secrets[k]).strip()
    for _, v in st.secrets.items():
        if isinstance(v, dict):
            for k in anahtarlar:
                if k in v and str(v[k]).strip():
                    return str(v[k]).strip()
    return varsayilan


def _ascii_dosya_adi(dosya_adi):
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ ", "cgiosuCGIOSU_")
    temiz = str(dosya_adi or "Ceki_Listesi.pdf").translate(tr_map)
    return "".join(c for c in temiz if c.isalnum() or c in ("_", "-", "."))


def _tek_mail_olustur(smtp_user, alici_eposta, konu, duz_govde, html_govde, pdf_bytes, dosya_adi):
    domain = smtp_user.split("@", 1)[1].strip() if "@" in smtp_user else "haccartekstil.com"
    msg = EmailMessage()
    msg["Subject"] = konu
    msg["From"] = formataddr(("Haccar Tekstil Sevkiyat", smtp_user))
    msg["Sender"] = smtp_user
    msg["Reply-To"] = smtp_user
    msg["To"] = alici_eposta
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=domain)

    msg.set_content(duz_govde, charset="utf-8")
    msg.add_alternative(html_govde, subtype="html", charset="utf-8")

    guvenli_ek_adi = _ascii_dosya_adi(dosya_adi)
    msg.add_attachment(
        pdf_bytes,
        maintype="application",
        subtype="pdf",
        filename=guvenli_ek_adi,
    )
    return msg


def _smtp_toplu_gonder(server_host, port, user, password, mesaj_listesi):
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE

    p = int(port)
    gonderilen = []
    hatalar = []

    if p == 465:
        with smtplib.SMTP_SSL(server_host, 465, context=context, timeout=25) as server:
            server.ehlo()
            server.login(user, password)
            for alici, msg in mesaj_listesi:
                try:
                    server.send_message(msg, from_addr=user, to_addrs=[alici])
                    gonderilen.append(alici)
                except Exception as e:
                    hatalar.append(f"{alici}: {e}")
    else:
        with smtplib.SMTP(server_host, p, timeout=25) as server:
            server.ehlo()
            if server.has_extn("STARTTLS"):
                server.starttls(context=context)
                server.ehlo()
            server.login(user, password)
            for alici, msg in mesaj_listesi:
                try:
                    server.send_message(msg, from_addr=user, to_addrs=[alici])
                    gonderilen.append(alici)
                except Exception as e:
                    hatalar.append(f"{alici}: {e}")

    return gonderilen, hatalar


def ceki_listesi_otomatik_mail_gonder(
    musteri_eposta,
    firma_adi,
    fis_no,
    tarih,
    top_sayisi,
    toplam_mt,
    toplam_kg,
    pdf_bytes,
    dosya_adi,
    ambar_adi="",
    sadece_musteri=False,
):
    smtp_server = _secret_al(["SMTP_SERVER", "EMAIL_HOST"], "")
    smtp_port = int(_secret_al(["SMTP_PORT", "EMAIL_PORT"], "465"))
    smtp_user = _secret_al(["SMTP_USER", "EMAIL_USER", "SENDER_EMAIL"], "")
    smtp_pass = _secret_al(["SMTP_PASSWORD", "EMAIL_PASSWORD", "SENDER_PASSWORD"], "")
    muhasebe_mail = _secret_al(["MUHASEBE_EMAIL"], "muhasebe@haccartekstil.com")

    if not smtp_user or not smtp_pass:
        return False, "SMTP_USER veya SMTP_PASSWORD Secrets içinde bulunamadı."

    if not smtp_server and "@" in smtp_user:
        domain = smtp_user.split("@", 1)[1].strip()
        smtp_server = f"mail.{domain}"

    alicilar = []
    m_temiz = str(musteri_eposta or "").strip().lower()
    if m_temiz and "@" in m_temiz:
        alicilar.append(m_temiz)

    if not sadece_musteri:
        muh_temiz = str(muhasebe_mail or "").strip().lower()
        if muh_temiz and "@" in muh_temiz and muh_temiz != m_temiz:
            alicilar.append(muh_temiz)

    if not alicilar:
        return False, "Müşterinin geçerli bir e-posta adresi bulunamadı."

    ambar_temiz = str(ambar_adi or "").strip()
    ambar_satir = f"Ambar / Nakliye: {ambar_temiz}\n" if ambar_temiz else ""
    ambar_html = f"<li><b>Ambar / Nakliye:</b> {ambar_temiz}</li>" if ambar_temiz else ""

    duz_govde = (
        f"Sayın {firma_adi},\n\n"
        f"Haccar Tekstil tarafından adınıza düzenlenen sevkiyata ait çeki listesi ekte bilgilerinize sunulmuştur.\n\n"
        f"- Fiş No: {fis_no}\n"
        f"- Sevkiyat Tarihi: {tarih}\n"
        f"- Toplam Top: {int(top_sayisi)} Top\n"
        f"- Toplam Metre: {float(toplam_mt):.2f} mt\n"
        f"- Toplam Kilo: {float(toplam_kg):.2f} kg\n"
        f"{ambar_satir}\n"
        f"Tüm geçmiş sevkiyatlarınıza ve güncel hazır stok kataloğumuza online müşteri portalımızdan ulaşabilirsiniz:\n"
        f"https://haccarstok-sevkiyat.streamlit.app/?musteri=1\n\n"
        f"İyi çalışmalar dileriz.\n"
        f"Haccar Tekstil San. Tic. Ltd. Şti."
    )

    html_govde = f"""
    <html>
      <body style="font-family: Arial, sans-serif; color: #1e293b; line-height: 1.55;">
        <p>Sayın <b>{firma_adi}</b>,</p>
        <p>Haccar Tekstil tarafından adınıza düzenlenen sevkiyata ait <b>çeki listesi</b> ekte PDF olarak bilgilerinize sunulmuştur.</p>
        <ul style="background:#f8fafc; padding:12px 24px; border-radius:8px; border:1px solid #e2e8f0;">
          <li><b>Fiş No:</b> {fis_no}</li>
          <li><b>Sevkiyat Tarihi:</b> {tarih}</li>
          <li><b>Toplam Top:</b> {int(top_sayisi)} Top</li>
          <li><b>Toplam Metre:</b> {float(toplam_mt):.2f} mt</li>
          <li><b>Toplam Kilo:</b> {float(toplam_kg):.2f} kg</li>
          {ambar_html}
        </ul>
        <p>
          Tüm geçmiş sevkiyatlarınıza ve güncel hazır stok kataloğumuza online müşteri portalımızdan dilediğiniz zaman ulaşabilirsiniz:<br>
          <a href="https://haccarstok-sevkiyat.streamlit.app/?musteri=1">Haccar Tekstil Online Müşteri Portalı</a>
        </p>
        <p style="margin-top:20px; color:#475569;">
          İyi çalışmalar dileriz,<br>
          <b>Haccar Tekstil San. Tic. Ltd. Şti.</b>
        </p>
      </body>
    </html>
    """

    konu = f"Haccar Tekstil - Ceki Listesi (Fis #{fis_no} | {firma_adi})"
    mesaj_listesi = [
        (alici, _tek_mail_olustur(smtp_user, alici, konu, duz_govde, html_govde, pdf_bytes, dosya_adi))
        for alici in alicilar
    ]

    denenecek_portlar = [smtp_port, 465 if smtp_port == 587 else 587]
    baglanti_hatalari = []

    for p in denenecek_portlar:
        try:
            gonderilenler, alici_hatalari = _smtp_toplu_gonder(smtp_server, p, smtp_user, smtp_pass, mesaj_listesi)
            if gonderilenler and not alici_hatalari:
                return True, f"E-posta gönderildi: {', '.join(gonderilenler)}"
            elif gonderilenler and alici_hatalari:
                return True, f"Gönderildi: {', '.join(gonderilenler)} | Gönderilemedi: {' ; '.join(alici_hatalari)}"
            else:
                baglanti_hatalari.append(f"{smtp_server}:{p} -> {' ; '.join(alici_hatalari)}")
        except Exception as e:
            baglanti_hatalari.append(f"{smtp_server}:{p} -> {e}")

    return False, f"Mail gönderim hatası: {' | '.join(baglanti_hatalari)}"
