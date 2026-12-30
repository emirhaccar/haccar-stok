zc_in1, zc_in2 = st.columns([1.2, 1])
            with zc_in1:
                anlik_ambar = st.text_input("🚚 Ambar / Nakliyeci Adı (Zarf için zorunlu) *", value=wa_bilgi.get("ambar", ""), placeholder="Örn: Bursa Anadolu Ambarı, Aras Kargo...", key="anlik_zarf_ambar")
            with zc_in2:
                anlik_aciklama = st.text_input("📝 Zarf Açıklaması (İsteğe bağlı)", placeholder="Örn: Şube teslim, İrsaliye içindedir...", key="anlik_zarf_aciklama")

            anlik_tel_ekle = st.checkbox("📞 Zarf üzerine telefon numarasını ekle", value=False, key="anlik_zarf_tel_ekle")
            anlik_adres_db, anlik_tel_db = musteri_tam_adres_bul(df_musteriler, wa_bilgi["firma"])
            anlik_tel_son = anlik_tel_db or wa_bilgi.get("telefon", "")

            if not anlik_ambar.strip():
                st.warning("⚠️ Zarf yazdırmak için yukarıdaki alana **Ambar / Nakliyeci Adı** girmelisiniz.")

            zc1, zc2 = st.columns(2)
            with zc1:
                whatsapp_pdf_gonder_butonu_ciz(wa_bilgi["pdf_bytes"], wa_bilgi["dosya_adi"], wa_bilgi["firma"], anlik_tel_son, "📲 WhatsApp PDF", "yeni_svk")
            with zc2:
                if anlik_ambar.strip():
                    zarf_pdf_anlik = pdf_zarf_olustur(
                        anlik_ambar.strip(),
                        wa_bilgi["firma"],
                        anlik_adres_db,
                        anlik_tel_son,
                        wa_bilgi["top_sayisi"],
                        telefon_ekle=anlik_tel_ekle,
                        aciklama_metni=anlik_aciklama.strip(),
                    )
                    zarf_dosya_anlik = f"Zarf_{wa_bilgi['fis_no']}.pdf"
                    zarf_yazdir_butonu_ciz(zarf_pdf_anlik, zarf_dosya_anlik, "✉️ Zarf Yazdır", "yeni_svk_zarf")
                else:
                    st.button("✉️ Zarf Yazdır (Ambar Adı Girin)", disabled=True, use_container_width=True, key="btn_anlik_zarf_pasif")
