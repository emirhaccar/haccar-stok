import streamlit as st
import pandas as pd
from datetime import datetime
import io
import json
import os
import urllib.request
from PIL import Image
from fpdf import FPDF
import gspread
from google.oauth2.service_account import Credentials
from google import genai
from google.genai import types

st.set_page_config(page_title="Haccar Tekstil | Stok & Sevkiyat", layout="wide")

# --- 1. ŞİFRELİ GİRİŞ ---
def sifre_kontrol():
    if "giris_yapildi" not in st.session_state:
        st.session_state["giris_yapildi"] = False
    if not st.session_state["giris_yapildi"]:
        st.title("🔒 Stok & Sevkiyat Sistemi")
        c1, _ = st.columns([1, 2])
        with c1:
            sifre = st.text_input("Erişim Şifresi", type="password")
            if st.button("Giriş Yap", type="primary"):
                if sifre == st.secrets["APP_PASSWORD"]:
                    st.session_state["giris_yapildi"] = True
                    st.rerun()
                else:
                    st.error("Hatalı şifre!")
        st.stop()

sifre_kontrol()

# --- 2. GOOGLE SHEETS BAĞLANTISI ---
@st.cache_resource
def baglan_gsheets():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    client = gspread.authorize(creds)
    return client.open("Isletme_Stok_DB")

sh = baglan_gsheets()
ws_kartela = sh.worksheet("kartela")
ws_eslestirme = sh.worksheet("eslestirme")
ws_toplar = sh.worksheet("toplar")
ws_sevkiyat = sh.worksheet("sevkiyatlar")

def tablo_cek(ws, kolonlar):
    veri = ws.get_all_records()
    if not veri:
        return pd.DataFrame(columns=kolonlar)
    df = pd.DataFrame(veri)
    for k in kolonlar:
        if k not in df.columns:
            df[k] = ""
    return df

# --- 3. TÜRKÇE KARAKTER DESTEKLİ PDF OLUŞTURUCU ---
def font_hazirla():
    font_yolu = "DejaVuSans.ttf"
    if not os.path.exists(font_yolu):
        url = "https://github.com/dejavu-fonts/dejavu-fonts/raw/version_2_37/ttf/DejaVuSans.ttf"
        urllib.request.urlretrieve(url, font_yolu)
    return font_yolu

def pdf_olustur(kalemler_df, fis_no, firma, tarih, logo_bytes=None):
    font_path = font_hazirla()
    pdf = FPDF()
    pdf.add_page()
    pdf.add_font("DejaVu", "", font_path)
    pdf.add_font("DejaVu", "B", font_path)

    # Manuel logo yüklendiyse sol üste ekle
    if logo_bytes is not None:
        img_stream = io.BytesIO(logo_bytes)
        pdf.image(img_stream, x=10, y=10, w=45)
        pdf.set_y(32)
    else:
        pdf.set_y(15)

    pdf.set_font("DejaVu", "B", 15)
    pdf.cell(0, 10, "ÇEKİ LİSTESİ", ln=True, align="R")
    pdf.set_font("DejaVu", "", 10)
    pdf.cell(0, 6, f"Fiş No: {fis_no}", ln=True, align="R")
    pdf.cell(0, 6, f"Tarih: {tarih}", ln=True, align="R")
    pdf.ln(4)

    pdf.set_font("DejaVu", "B", 11)
    pdf.cell(0, 8, f"Müşteri / Firma: {firma}", ln=True)
    pdf.ln(3)

    # Sade 4 Sütunlu Tablo
    pdf.set_fill_color(240, 240, 240)
    pdf.set_font("DejaVu", "B", 10)
    basliklar = ["Kalite Adı", "Renk No", "Metre (mt)", "Kilo (kg)"]
    genislikler = [70, 50, 35, 35]
    hizalar = ["L", "C", "R", "R"]

    for i in range(4):
        pdf.cell(genislikler[i], 9, basliklar
