import streamlit as st
import io
import json
import re
import time
from PIL import Image, ImageOps
from google import genai
from google.genai import types

from utils import tr_kucuk, barkod_temizle, ocr_sayi_duzelt


def fisi_yapay_zeka_ile_oku(image_bytes):
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)
    img.thumbnail((1600, 1600))
    if img.mode in ("RGBA", "P", "LA"):
        arka_plan = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        arka_plan.paste(img, mask=img.split()[-1])
        img = arka_plan
    elif img.mode != "RGB":
        img = img.convert("RGB")

    temiz_buf = io.BytesIO()
    img.save(temiz_buf, format="JPEG", quality=90)
    temiz_buf.seek(0)
    temiz_img = Image.open(temiz_buf)

    prompt = """
    Bu bir boyahane / fason kumaş çeki listesi fotoğrafıdır. Fotoğraf yan veya ters çekilmiş olabilir, önce metni doğru yöne çevirerek dikkatlice oku.
    Sadece aşağıdaki JSON formatında yanıt ver, başka açıklama yazma:
    {
      "boyahane": "Fişi kesen boyahane veya fason firma adı (NOT: 'HACCAR TEKSTİL' malın sahibi/müşteridir, onu boyahane olarak YAZMA! Eğer fişte 'Acarer' geçiyorsa VEYA kumaş/renk bilgisi 'Abraham Saten' / 'Petrol' gibi Acarer Boyahanesi çeki listesi şablonundaysa mutlaka 'Acarer Boyahanesi' yaz. Başlıkta başka boyahane adı okunmuyorsa 'Fason Boyahane' yaz)",
      "kumas_cinsi": "Fişte yazan kumaş cinsi / kalitesi",
      "boyahane_renk_kodu": "Fişte yazan renk-varyant adı ve kodu",
      "toplar": [
        {"barkod": "Topun barkod veya seri numarası (yoksa boş string '')", "metre": 68.10, "kg": 20.80}
      ]
    }
    ÇOK ÖNEMLİ KURALLAR:
    - Fişteki her top satırının varsa 'Barkod No / Seri No / Top No' değerini 'barkod' alanına eksiksiz yaz (yoksa "" yaz). Sıra numarası (1, 2, 3...) ile barkod numarasını karıştırma!
    - Fişteki her top satırının 'Metre' ve 'NET Kg' (veya Kg) değerini ondalıklı sayı olarak oku (örneğin 68,10 -> 68.10, 20,80 -> 20.80).
    - ASLA virgülü/noktayı silip 6810 veya 2080 yapma!
    - En alttaki 'Toplam' satırını listeye EKLEME, sadece tek tek topları ekle.
    - Fişte kilo sütunu yoksa kg değerini 0.0 yaz.
    """

    aday_modeller = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash-lite"]
    son_hata = None

    for model_adi in aday_modeller:
        for deneme in range(2):
            try:
                resp = client.models.generate_content(
                    model=model_adi,
                    contents=[temiz_img, prompt],
                    config=types.GenerateContentConfig(response_mime_type="application/json")
                )
                ham_metin = (resp.text or "").strip()
                if ham_metin.startswith("```"):
                    ham_metin = re.sub(r"^```[a-zA-Z]*\n?", "", ham_metin)
                    ham_metin = re.sub(r"\n?```$", "", ham_metin).strip()
                veri = json.loads(ham_metin)

                if any(k in tr_kucuk(veri.get("kumas_cinsi", "") + veri.get("boyahane_renk_kodu", "") + veri.get("boyahane", "")) for k in ["abraham", "petrol", "acarer"]):
                    veri["boyahane"] = "Acarer Boyahanesi"

                for t in veri.get("toplar", []):
                    t["barkod"] = barkod_temizle(t.get("barkod", ""))
                    t["metre"] = ocr_sayi_duzelt(t.get("metre", 0), max_makul=250.0)
                    t["kg"] = ocr_sayi_duzelt(t.get("kg", 0), max_makul=120.0)
                return veri
            except Exception as e:
                son_hata = e
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    break
                time.sleep(1.2 * (deneme + 1))

    raise RuntimeError(f"Fiş okunamadı: {son_hata}")
