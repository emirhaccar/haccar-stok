import smtplib
import ssl
from email.message import EmailMessage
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
):
    smtp_server = _secret_al(["SMTP_SERVER", "EMAIL_HOST"], "smtp.gmail.com")
    smtp_port = int(_secret_al(["SMTP_PORT", "EMAIL_PORT"], "465"))
    smtp_user = _secret_al(["SMTP_USER", "EMAIL_USER", "SENDER_EMAIL"], "")
    smtp_pass = _secret_al(["SMTP_PASSWORD", "EMAIL_PASSWORD", "SENDER_PASSWORD"], "")
    muhasebe_mail = _secret_al(["MUHASEBE_EMAIL"], "muhasebe@haccartekstil.com")

    if not smtp_user or not smtp_pass:
        return False, "SMTP mail ayarları (Secrets) henüz tanımlanmamış."

    alicilar = []
    m_temiz = str(musteri_eposta or "").strip()
    if m_temiz and "@" in m_temiz:
        alicilar.append(m_temiz)
    if muhasebe_mail and "@" in muhasebe_mail and muhasebe_mail.lower() != m_temiz.lower():
        alicilar.append(muhasebe_mail)

    if not alicilar:
        return False, "Geçerli alıcı e-posta adresi bulunamadı."

    ambar_satir = f"Ambar / Nakliye: {ambar_adi}\n" if str(ambar_adi or "").strip() else ""
    govde = (
        f"Sayın {firma_adi},\n\n"
        f"Haccar Tekstil tarafından adınıza düzenlenen sevkiyata ait çeki listesi ekte bilgilerinize sunulmuştur.\n\n"
        f"• Fiş No: {fis_no}\n"
        f"• Sevkiyat Tarihi: {tarih}\n"
        f"• Toplam Top: {int(top_sayisi)} Top\n"
        f"• Toplam Metre: {float(toplam_mt):.2f} mt\n"
        f"• Toplam Kilo: {float(toplam_kg):.2f} kg\n"
        f"{ambar_satir}\n"
        f"Ayrıca tüm geçmiş sevkiyatlarınıza ve anlık kumaş stoklarımıza online müşteri portalımızdan dilediğiniz zaman ulaşabilirsiniz:\n"
        f"https://haccarstok-sevkiyat.streamlit.app/?musteri=1\n\n"
        f"İyi çalışmalar dileriz.\n"
        f"Haccar Tekstil San. Tic. Ltd. Şti."
    )

    msg = EmailMessage()
    msg["Subject"] = f"Haccar Tekstil — Çeki Listesi (Fiş #{fis_no} | {firma_adi})"
    msg["From"] = f"Haccar Tekstil Sevkiyat <{smtp_user}>"
    msg["To"] = ", ".join(alicilar)
    msg.set_content(govde)
    msg.add_attachment(
        pdf_bytes,
        maintype="application",
        subtype="pdf",
        filename=dosya_adi,
    )

    try:
        context = ssl.create_default_context()
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_server, smtp_port, context=context, timeout=15) as server:
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_server, smtp_port, timeout=15) as server:
                server.starttls(context=context)
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        return True, f"E-posta gönderildi: {', '.join(alicilar)}"
    except Exception as e:
        return False, f"Mail gönderim hatası: {e}"
