import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import base64
import json

from config_db import (
    ws_kartela,
    ws_musteriler,
    ws_kullanicilar,
    KARTELA_KOLONLARI,
    MUSTERI_KOLONLARI,
    KULLANICI_KOLONLARI,
    kolonlari_tamamla,
    kartela_gorseli_drive_yukle,
    kartela_gorsel_kolonu_guncelle,
    drive_gorsel_bytes_getir,
    onbellegi_temizle,
)
from utils import (
    sayi_temizle,
    tr_kucuk,
    metin_hucre_temizle,
    musteri_excel_ayristir,
)


def _kartela_foto_js_yukleyici(etiket="📷 Kumaş Fotoğrafı Çek / Seç", uid="k1"):
    """
    Kartela fotoğrafını sunucuya göndermeden önce tarayıcıda ~32 KB JPEG'e küçültür.
    Böylece hem telefonda takılmaz hem de Drive/Sheets sınırlarına takılmadan anında kaydedilir.
    """
    bilesen_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="utf-8">
    <style>
      * {{ box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
      body {{ margin: 0; padding: 2px; background: transparent; }}
      .box {{
        border: 1.8px dashed #94a3b8;
        border-radius: 8px;
        padding: 10px;
        text-align: center;
        background: #f8fafc;
        cursor: pointer;
        display: block;
      }}
      .box:hover {{ border-color: #2563eb; background: #eff6ff; }}
      .btn-lbl {{
        display: inline-block;
        background: #334155;
        color: #fff;
        padding: 7px 14px;
        border-radius: 6px;
        font-size: 13px;
        font-weight: 600;
      }}
      .status {{ margin-top: 6px; font-size: 12px; color: #475569; }}
    </style>
    </head>
    <body>
      <label class="box" for="in_{uid}">
        <div class="btn-lbl">{etiket}</div>
        <div class="status" id="st_{uid}">Telefondan çekilen fotoğraflar otomatik küçültülür</div>
      </label>
      <input type="file" id="in_{uid}" accept="image/*" style="display:none" />
      <script>
        const fileIn = document.getElementById("in_{uid}");
        const stTxt = document.getElementById("st_{uid}");
        function sendMsg(type, data) {{
          window.parent.postMessage(Object.assign({{ isStreamlitMessage: true, type: type }}, data), "*");
        }}
        window.addEventListener("message", function(event) {{
          if (event.data && event.data.type === "streamlit:render") {{
            sendMsg("streamlit:setFrameHeight", {{ height: 80 }});
          }}
        }});
        sendMsg("streamlit:componentReady", {{ apiVersion: 1 }});
        sendMsg("streamlit:setFrameHeight", {{ height: 80 }});

        fileIn.addEventListener("change", function(e) {{
          const file = e.target.files && e.target.files[0];
          if (!file) return;
          stTxt.innerText = "⏳ Fotoğraf küçültülüyor...";
          const reader = new FileReader();
          reader.onload = function(ev) {{
            const img = new Image();
            img.onload = function() {{
              let w = img.width, h = img.height;
              const maxDim = 900;
              if (w > maxDim || h > maxDim) {{
                if (w > h) {{ h = Math.round((h * maxDim) / w); w = maxDim; }}
                else {{ w = Math.round((w * maxDim) / h); h = maxDim; }}
              }}
              const canvas = document.createElement("canvas");
              canvas.width = w; canvas.height = h;
              const ctx = canvas.getContext("2d");
              ctx.fillStyle = "#FFFFFF";
              ctx.fillRect(0, 0, w, h);
              ctx.drawImage(img, 0, 0, w, h);

              let q = 0.78;
              let dataUrl = canvas.toDataURL("image/jpeg", q);
              while (dataUrl.length > 44000 && q > 0.35) {{
                q -= 0.08;
                dataUrl = canvas.toDataURL("image/jpeg", q);
              }}
              const b64 = dataUrl.split(",")[1];
              const kb = Math.round((b64.length * 3 / 4) / 1024);
              stTxt.innerText = "✅ Hazır (" + kb + " KB) — Kaydet butonuna basabilirsiniz";
              sendMsg("streamlit:setComponentValue", {{
                value: JSON.stringify({{ b64: b64, kb: kb, ts: Date.now() }})
              }});
            }};
            img.src = ev.target.result;
          }};
          reader.readAsDataURL(file);
        }});
      </script>
    </body>
    </html>
    """
    return components.html(bilesen_html, height=84)


def render_renk_eslestirme(df_eslestirme):
    st.subheader("🔗 Boyahane → Kartela Renk Eşleştirme Havuzu")
    st.dataframe(df_eslestirme, use_container_width=True, hide_index=True)


def render_ozet_kartela_musteriler(df_kartela, df_toplar, df_musteriler, df_kullanicilar, admin_mi):
    c1, c2 = st.columns([1, 2])
    with c1:
        st.subheader("Yeni Kartela Kartı")
        r_no = st.text_input("Renk No (Benzersiz)")
        k_ad = st.text_input("Kalite Adı")
        r_ad = st.text_input("Renk Açıklaması")

        js_yeni_k = _kartela_foto_js_yukleyici("📷 Kartela Fotoğrafı Çek / Seç (Opsiyonel)", uid="yeni_k")
        if isinstance(js_yeni_k, str) and js_yeni_k.startswith("{"):
            try:
                v = json.loads(js_yeni_k)
                if v.get("ts") and st.session_state.get("yeni_k_ts") != v["ts"]:
                    st.session_state["yeni_k_ts"] = v["ts"]
                    st.session_state["yeni_k_bytes"] = base64.b64decode(v["b64"])
            except Exception:
                pass

        if st.session_state.get("yeni_k_bytes"):
            st.image(st.session_state["yeni_k_bytes"], width=140, caption="Seçili kartela görseli")

        if st.button("Kartı Kaydet", type="primary", use_container_width=True):
            if r_no and k_ad:
                if not df_kartela.empty and r_no.strip() in df_kartela["renk_no"].astype(str).values:
                    st.error("Bu Renk No zaten kayıtlı!")
                else:
                    with st.spinner("Kartela kaydediliyor..."):
                        kolonlari_tamamla(ws_kartela, KARTELA_KOLONLARI)
                        g_ref = ""
                        sec_bytes = st.session_state.get("yeni_k_bytes")
                        if sec_bytes:
                            g_ref = kartela_gorseli_drive_yukle(sec_bytes, r_no.strip())
                        ws_kartela.append_row([r_no.strip(), k_ad.strip(), r_ad.strip(), g_ref], value_input_option="USER_ENTERED")
                    st.session_state.pop("yeni_k_bytes", None)
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ {r_no.strip()} - {k_ad.strip()} kartelaya eklendi!"
                    st.rerun()

        if not df_kartela.empty:
            st.markdown("---")
            st.markdown("**🖼️ Mevcut Kartelaya Fotoğraf Yükle / Güncelle**")
            k_secenek_listesi = [
                f"{str(r['renk_no']).strip()} | {str(r['kalite_ad']).strip()} ({str(r['renk_adi']).strip()})" + (" [📷 Yüklü]" if str(r.get("gorsel_url", "")).strip() else "")
                for _, r in df_kartela.iterrows()
            ]
            secili_k_foto_hedef = st.selectbox("Renk Seçin", k_secenek_listesi, key="mevcut_kartela_foto_sec")

            js_gunc_k = _kartela_foto_js_yukleyici("📷 Kartela Fotoğrafı Çek / Seç", uid="gunc_k")
            if isinstance(js_gunc_k, str) and js_gunc_k.startswith("{"):
                try:
                    v2 = json.loads(js_gunc_k)
                    if v2.get("ts") and st.session_state.get("gunc_k_ts") != v2["ts"]:
                        st.session_state["gunc_k_ts"] = v2["ts"]
                        st.session_state["gunc_k_bytes"] = base64.b64decode(v2["b64"])
                except Exception:
                    pass

            if st.session_state.get("gunc_k_bytes"):
                st.image(st.session_state["gunc_k_bytes"], width=140, caption="Yüklenecek görsel")

            if st.button("📤 Fotoğrafı Kartelaya Kaydet", use_container_width=True, key="btn_kartela_foto_guncelle"):
                gunc_bytes = st.session_state.get("gunc_k_bytes")
                if not gunc_bytes:
                    st.warning("Lütfen önce yukarıdan bir fotoğraf çekin veya seçin.")
                else:
                    hedef_r_no = secili_k_foto_hedef.split(" | ")[0].strip()
                    with st.spinner("Kartela fotoğrafı kaydediliyor..."):
                        g_ref = kartela_gorseli_drive_yukle(gunc_bytes, hedef_r_no)
                        kartela_gorsel_kolonu_guncelle(hedef_r_no, g_ref)
                    st.session_state.pop("gunc_k_bytes", None)
                    drive_gorsel_bytes_getir.clear()
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = f"✅ **{hedef_r_no}** kartela fotoğrafı güncellendi!"
                    st.rerun()

    with c2:
        st.subheader("Anlık Depo Özeti")
        if not df_kartela.empty:
            df_kartela = df_kartela.copy()
            df_kartela["renk_no"] = df_kartela["renk_no"].astype(str)
            if not df_toplar.empty:
                dep = df_toplar[df_toplar["durum"] == "Depoda"].copy()
                dep["renk_no"] = dep["renk_no"].astype(str)
                dep["metre"] = dep["metre"].apply(sayi_temizle)
                dep["kg"] = dep["kg"].apply(sayi_temizle)
                grp = dep.groupby("renk_no", as_index=False).agg(Top=("id", "count"), Metre=("metre", "sum"), Kg=("kg", "sum"))
                stok_ozet = df_kartela[["renk_no", "kalite_ad", "renk_adi"]].merge(grp, on="renk_no", how="left").fillna(0)
            else:
                stok_ozet = df_kartela[["renk_no", "kalite_ad", "renk_adi"]].copy()
                stok_ozet["Top"], stok_ozet["Metre"], stok_ozet["Kg"] = 0, 0.0, 0.0
            stok_ozet["Fotoğraf"] = df_kartela["gorsel_url"].apply(lambda x: "✅ Var" if str(x).strip() else "-") if "gorsel_url" in df_kartela.columns else "-"
            st.dataframe(stok_ozet, use_container_width=True, hide_index=True)

    if admin_mi:
        st.markdown("---")
        st.subheader("🔐 Kullanıcı & Yetki Yönetimi (Admin Paneli)")
        uk1, uk2 = st.columns([1, 1.5])
        with uk1:
            st.markdown("**Yeni Kullanıcı Ekle**")
            yeni_kul_ad = st.text_input("Kullanıcı Adı (Örn: Ahmet, Depo1)", key="yeni_kul_ad")
            yeni_kul_sifre = st.text_input("Şifre", key="yeni_kul_sifre")
            yeni_kul_rol = st.selectbox("Rol / Yetki", ["Personel", "Admin"], key="yeni_kul_rol")
            if st.button("➕ Kullanıcıyı Oluştur", type="primary", use_container_width=True, key="btn_yeni_kul_ekle"):
                ad_temiz = yeni_kul_ad.strip()
                sifre_temiz = yeni_kul_sifre.strip()
                if not ad_temiz or not sifre_temiz:
                    st.error("Kullanıcı adı ve şifre boş bırakılamaz.")
                else:
                    mevcut_kul_adlari = [tr_kucuk(x.strip()) for x in df_kullanicilar["kullanici_adi"].astype(str).tolist()]
                    if tr_kucuk(ad_temiz) in mevcut_kul_adlari:
                        st.error("Bu kullanıcı adı zaten kayıtlı!")
                    else:
                        kolonlari_tamamla(ws_kullanicilar, KULLANICI_KOLONLARI)
                        ws_kullanicilar.append_row([ad_temiz, sifre_temiz, yeni_kul_rol, "Aktif"], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ '{ad_temiz}' ({yeni_kul_rol}) kullanıcısı oluşturuldu!"
                        st.rerun()

        with uk2:
            st.markdown("**Kayıtlı Kullanıcılar & Şifre / Durum Düzenleme**")
            kul_tablo_df = df_kullanicilar[KULLANICI_KOLONLARI].copy()
            for col in KULLANICI_KOLONLARI:
                kul_tablo_df[col] = kul_tablo_df[col].fillna("").astype(str)
            duz_kul = st.data_editor(
                kul_tablo_df,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                column_config={
                    "kullanici_adi": st.column_config.TextColumn("Kullanıcı Adı"),
                    "sifre": st.column_config.TextColumn("Şifre"),
                    "rol": st.column_config.SelectboxColumn("Rol", options=["Admin", "Personel"], default="Personel"),
                    "durum": st.column_config.SelectboxColumn("Durum", options=["Aktif", "Pasif"], default="Aktif"),
                },
                key="kullanici_editor_tablo"
            )
            if st.button("💾 Kullanıcı Değişikliklerini Kaydet", use_container_width=True, key="btn_kul_guncelle"):
                temiz_k = duz_kul[duz_kul["kullanici_adi"].notna() & (duz_kul["kullanici_adi"].astype(str).str.strip() != "")]
                aktif_admin_var = any(
                    (str(r.get("rol", "")).strip() == "Admin") and (str(r.get("durum", "Aktif")).strip() != "Pasif")
                    for _, r in temiz_k.iterrows()
                )
                if not aktif_admin_var:
                    st.error("❌ Sistemde en az 1 aktif Admin kalmalıdır!")
                else:
                    satirlar = [KULLANICI_KOLONLARI] + [
                        [
                            metin_hucre_temizle(r.get("kullanici_adi", "")),
                            metin_hucre_temizle(r.get("sifre", "")),
                            metin_hucre_temizle(r.get("rol", "Personel")) or "Personel",
                            metin_hucre_temizle(r.get("durum", "Aktif")) or "Aktif",
                        ]
                        for _, r in temiz_k.iterrows()
                    ]
                    ws_kullanicilar.clear()
                    ws_kullanicilar.update("A1", satirlar, value_input_option="USER_ENTERED")
                    onbellegi_temizle()
                    st.session_state["basari_mesaji"] = "✅ Kullanıcı ve yetki ayarları güncellendi!"
                    st.rerun()

    st.markdown("---")
    st.subheader("👥 Kayıtlı Müşteri Havuzu (Sevk Adresi, Telefon & Katalog Şifresi)")

    def musteri_havuzu_filtrele(df_kaynak, arama_str):
        if df_kaynak.empty or not arama_str.strip():
            return df_kaynak
        q = tr_kucuk(arama_str.strip())
        maske = pd.Series(False, index=df_kaynak.index)
        for col in ["firma_adi", "telefon", "adres", "il", "ilce", "vergi_no"]:
            if col in df_kaynak.columns:
                maske |= df_kaynak[col].fillna("").astype(str).apply(lambda x: q in tr_kucuk(x))
        return df_kaynak[maske].reset_index(drop=True)

    if admin_mi:
        mc1, mc2 = st.columns([1, 1.5])
        with mc1:
            st.markdown("**Excel Şablonundan Toplu Müşteri Yükle**")
            musteri_dosya = st.file_uploader("Müşteri Excel / CSV dosyasını seçin", type=["xlsx", "xls", "csv"], key="musteri_excel_uploader")
            if st.button("📥 Excel'den Müşterileri İçeri Al", type="primary", use_container_width=True):
                if musteri_dosya is None:
                    st.warning("Lütfen önce bir Excel veya CSV dosyası seçin.")
                else:
                    try:
                        yuklenen_df = pd.read_csv(musteri_dosya, dtype=str, header=None) if musteri_dosya.name.endswith(".csv") else pd.read_excel(musteri_dosya, dtype=str, header=None)
                        ayristirilanlar = musteri_excel_ayristir(yuklenen_df)
                        if not ayristirilanlar:
                            st.warning("Geçerli müşteri satırı bulunamadı.")
                        else:
                            mevcut_sozluk = {metin_hucre_temizle(r.get("firma_adi", "")): {k: metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI} for _, r in df_musteriler.iterrows() if metin_hucre_temizle(r.get("firma_adi", ""))}
                            yeni_s, gunc_s = 0, 0
                            for kayit in ayristirilanlar:
                                f_ad = kayit["firma_adi"]
                                if f_ad in mevcut_sozluk:
                                    for k in MUSTERI_KOLONLARI:
                                        if k not in ("firma_adi", "portal_sifre") and kayit.get(k):
                                            mevcut_sozluk[f_ad][k] = kayit[k]
                                    gunc_s += 1
                                else:
                                    mevcut_sozluk[f_ad] = kayit
                                    yeni_s += 1
                            ws_musteriler.clear()
                            ws_musteriler.update("A1", [MUSTERI_KOLONLARI] + [[v.get(k, "") for k in MUSTERI_KOLONLARI] for v in mevcut_sozluk.values()], value_input_option="USER_ENTERED")
                            onbellegi_temizle()
                            st.session_state["basari_mesaji"] = f"✅ {yeni_s} yeni müşteri eklendi, {gunc_s} güncellendi!"
                            st.rerun()
                    except Exception as e:
                        st.error(f"Hata: {e}")

            with st.expander("➕ Tekli Müşteri Ekle"):
                tc1, tc2 = st.columns(2)
                with tc1:
                    tek_firma = st.text_input("Müşteri / Firma Adı", key="tek_firma")
                    tek_eposta = st.text_input("E-posta", key="tek_eposta")
                    tek_il = st.text_input("İl", key="tek_il")
                    tek_vd = st.text_input("Vergi Dairesi", key="tek_vd")
                with tc2:
                    tek_tel = st.text_input("WhatsApp Telefon No", key="tek_tel")
                    tek_adres = st.text_input("Adres", key="tek_adres")
                    tek_ilce = st.text_input("İlçe", key="tek_ilce")
                    tek_vn = st.text_input("Vergi Numarası", key="tek_vn")
                if st.button("Müşteriyi Kaydet", key="btn_tek_musteri", use_container_width=True):
                    if not tek_firma.strip():
                        st.error("Müşteri adı boş olamaz.")
                    else:
                        ws_musteriler.append_row([tek_firma.strip(), tek_tel.strip(), tek_eposta.strip(), tek_adres.strip(), tek_il.strip(), tek_ilce.strip(), tek_vd.strip(), tek_vn.strip(), "", ""], value_input_option="USER_ENTERED")
                        onbellegi_temizle()
                        st.session_state["basari_mesaji"] = f"✅ {tek_firma.strip()} eklendi!"
                        st.rerun()

        with mc2:
            st.markdown(f"**Kayıtlı Müşteri Havuzu ({len(df_musteriler)} Cari)**")
            musteri_arama = st.text_input("🔍 Müşteri Ara (Firma adı, telefon, adres, il, ilçe)", placeholder="Örn: İpekyol, Merter, 0532...", key="musteri_havuzu_arama")
            gosterim_k = ["firma_adi", "telefon", "portal_sifre", "adres", "ilce", "il", "eposta", "vergi_dairesi", "vergi_no", "not"]
            mus_tam_df = df_musteriler.copy() if not df_musteriler.empty else pd.DataFrame(columns=MUSTERI_KOLONLARI)
            for col in MUSTERI_KOLONLARI:
                if col not in mus_tam_df.columns:
                    mus_tam_df[col] = ""
                mus_tam_df[col] = mus_tam_df[col].fillna("").astype(str)
            mus_tam_df = mus_tam_df[gosterim_k].reset_index(drop=True)

            if musteri_arama.strip():
                q_mus = tr_kucuk(musteri_arama.strip())
                mus_maske = pd.Series(False, index=mus_tam_df.index)
                for col in ["firma_adi", "telefon", "adres", "il", "ilce", "vergi_no"]:
                    mus_maske |= mus_tam_df[col].apply(lambda x: q_mus in tr_kucuk(x))
                st.caption(f"🔎 Arama sonucu: **{int(mus_maske.sum())}** müşteri bulundu (Doğrudan düzenleyip kaydedebilirsiniz).")
            else:
                mus_maske = pd.Series(True, index=mus_tam_df.index)

            gorunen_mus_df = mus_tam_df[mus_maske].reset_index(drop=True)
            duz_m = st.data_editor(
                gorunen_mus_df,
                num_rows="dynamic" if not musteri_arama.strip() else "fixed",
                use_container_width=True,
                hide_index=True,
                height=380,
                column_config={
                    "firma_adi": st.column_config.TextColumn("Firma Adı"),
                    "telefon": st.column_config.TextColumn("Telefon"),
                    "portal_sifre": st.column_config.TextColumn("🔑 Katalog Şifresi"),
                    "adres": st.column_config.TextColumn("Sevk Adresi"),
                    "ilce": st.column_config.TextColumn("İlçe"),
                    "il": st.column_config.TextColumn("İl"),
                    "eposta": st.column_config.TextColumn("E-posta"),
                    "vergi_dairesi": st.column_config.TextColumn("Vergi Dairesi"),
                    "vergi_no": st.column_config.TextColumn("Vergi No"),
                    "not": st.column_config.TextColumn("Not"),
                },
                key=f"musteri_editor_tablo_{musteri_arama.strip()}"
            )
            if st.button("💾 Müşteri Tablosu Değişikliklerini Kaydet", type="primary", use_container_width=True, key="btn_musteri_guncelle"):
                diger_mus = mus_tam_df[~mus_maske][MUSTERI_KOLONLARI].copy()
                guncel_mus_parca = duz_m[MUSTERI_KOLONLARI].copy()
                guncel_mus_parca = guncel_mus_parca[guncel_mus_parca["firma_adi"].notna() & (guncel_mus_parca["firma_adi"].astype(str).str.strip() != "")]
                birlesik_mus = pd.concat([diger_mus, guncel_mus_parca], ignore_index=True)
                satirlar = [MUSTERI_KOLONLARI] + [[metin_hucre_temizle(r.get(k, "")) for k in MUSTERI_KOLONLARI] for _, r in birlesik_mus.iterrows()]
                ws_musteriler.clear()
                ws_musteriler.update("A1", satirlar, value_input_option="USER_ENTERED")
                onbellegi_temizle()
                st.session_state["basari_mesaji"] = "✅ Müşteri bilgileri başarıyla güncellendi!"
                st.rerun()
    else:
        st.info("🔒 Toplu müşteri tablosu düzenleme yetkisi Admin hesabındadır; sevkiyat yaparken tanımlı olmayan müşteriyi arama kutusuna adını yazarak ekleyebilirsiniz.")
        musteri_arama_pers = st.text_input("🔍 Müşteri Ara (Firma adı, telefon, adres, il, ilçe)", placeholder="Örn: İpekyol, Merter, 0532...", key="musteri_havuzu_arama_pers")
        if not df_musteriler.empty:
            pers_kolonlar = ["firma_adi", "telefon", "adres", "ilce", "il"]
            pers_df = df_musteriler[pers_kolonlar].copy()
            for col in pers_kolonlar:
                pers_df[col] = pers_df[col].fillna("").astype(str)
            filtreli_pers = musteri_havuzu_filtrele(pers_df, musteri_arama_pers)
            st.caption(f"📋 Gösterilen kayıt: **{len(filtreli_pers)}** / {len(pers_df)} müşteri")
            st.dataframe(
                filtreli_pers,
                use_container_width=True,
                hide_index=True,
                height=380,
                column_config={
                    "firma_adi": st.column_config.TextColumn("Müşteri / Firma Adı"),
                    "telefon": st.column_config.TextColumn("Telefon No"),
                    "adres": st.column_config.TextColumn("Sevk Adresi"),
                    "ilce": st.column_config.TextColumn("İlçe"),
                    "il": st.column_config.TextColumn("İl"),
                }
            )
