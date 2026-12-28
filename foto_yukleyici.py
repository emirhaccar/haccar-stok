import os
import tempfile
import base64
import json
import streamlit as st
import streamlit.components.v1 as components

_BILESEN_DIZINI = os.path.join(tempfile.gettempdir(), "haccar_foto_comp_v1")
os.makedirs(_BILESEN_DIZINI, exist_ok=True)

_INDEX_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; padding: 2px; background: transparent; }
  .box {
    border: 2px dashed #94a3b8;
    border-radius: 10px;
    padding: 12px;
    text-align: center;
    background: #f8fafc;
    cursor: pointer;
    display: block;
    transition: all 0.15s;
  }
  .box:hover { border-color: #2563eb; background: #eff6ff; }
  .btn-lbl {
    display: inline-block;
    background: #1e293b;
    color: #fff;
    padding: 9px 16px;
    border-radius: 8px;
    font-size: 13.5px;
    font-weight: 600;
  }
  .status { margin-top: 7px; font-size: 12px; color: #475569; }
</style>
</head>
<body>
  <label class="box" for="fileIn">
    <div class="btn-lbl" id="btnLbl">📷 Fotoğraf Çek veya Seç</div>
    <div class="status" id="stTxt">Kameradan çekilen fotoğraflar telefonda otomatik küçültülür</div>
  </label>
  <input type="file" id="fileIn" accept="image/*" style="display:none" />

  <script>
    const fileIn = document.getElementById("fileIn");
    const stTxt = document.getElementById("stTxt");
    const btnLbl = document.getElementById("btnLbl");
    let maxDim = 1600;
    let initQuality = 0.82;
    let maxBase64Len = 260000;

    function sendMsg(type, data) {
      window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: type }, data), "*");
    }

    window.addEventListener("message", function(event) {
      if (event.data && event.data.type === "streamlit:render") {
        const args = event.data.args || {};
        if (args.etiket) btnLbl.innerText = args.etiket;
        if (args.max_dim) maxDim = args.max_dim;
        if (args.quality) initQuality = args.quality;
        if (args.max_b64_len) maxBase64Len = args.max_b64_len;
        sendMsg("streamlit:setFrameHeight", { height: 88 });
      }
    });

    sendMsg("streamlit:componentReady", { apiVersion: 1 });
    sendMsg("streamlit:setFrameHeight", { height: 88 });

    fileIn.addEventListener("change", function(e) {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const mb = (file.size / 1024 / 1024).toFixed(1);
      stTxt.innerText = "⏳ Sıkıştırılıyor (" + mb + " MB)...";

      const reader = new FileReader();
      reader.onload = function(ev) {
        const img = new Image();
        img.onload = function() {
          let w = img.width;
          let h = img.height;
          if (w > maxDim || h > maxDim) {
            if (w > h) {
              h = Math.round((h * maxDim) / w);
              w = maxDim;
            } else {
              w = Math.round((w * maxDim) / h);
              h = maxDim;
            }
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.fillStyle = "#FFFFFF";
          ctx.fillRect(0, 0, w, h);
          ctx.drawImage(img, 0, 0, w, h);

          let q = initQuality;
          let dataUrl = canvas.toDataURL("image/jpeg", q);
          while (dataUrl.length > maxBase64Len && q > 0.35) {
            q -= 0.08;
            dataUrl = canvas.toDataURL("image/jpeg", q);
          }

          const b64 = dataUrl.split(",")[1];
          const kb = Math.round((b64.length * 3 / 4) / 1024);
          stTxt.innerText = "✅ Aktarıldı (" + kb + " KB)";

          sendMsg("streamlit:setComponentValue", {
            value: JSON.stringify({
              name: file.name.replace(/\\.[^.]+$/, "") + ".jpg",
              b64: b64,
              kb: kb,
              ts: Date.now()
            })
          });
        };
        img.onerror = function() {
          stTxt.innerText = "⚠️ Görsel okunamadı, tekrar deneyin.";
        };
        img.src = ev.target.result;
      };
      reader.readAsDataURL(file);
    });
  </script>
</body>
</html>
"""

with open(os.path.join(_BILESEN_DIZINI, "index.html"), "w", encoding="utf-8") as _f:
    _f.write(_INDEX_HTML)

_foto_component = components.declare_component("haccar_foto_yukleyici", path=_BILESEN_DIZINI)


def mobil_foto_al(etiket="📷 Fotoğraf Çek veya Seç", max_dim=1600, quality=0.82, max_b64_len=260000, key="foto_comp"):
    """
    Tarayıcıda sıkıştırılmış fotoğrafı gerçek Streamlit component değeri olarak Python'a döndürür.
    Dönüş: {"bytes": bytes, "name": str, "kb": int, "ts": int} veya None
    """
    ham_sonuc = _foto_component(
        etiket=etiket,
        max_dim=max_dim,
        quality=quality,
        max_b64_len=max_b64_len,
        key=key,
        default=None,
    )
    if isinstance(ham_sonuc, str) and ham_sonuc.startswith("{"):
        try:
            veri = json.loads(ham_sonuc)
            if veri.get("b64"):
                return {
                    "bytes": base64.b64decode(veri["b64"]),
                    "name": veri.get("name", "foto.jpg"),
                    "kb": veri.get("kb", 0),
                    "ts": veri.get("ts", 0),
                }
        except Exception:
            return None
    return None
