from utils import (
    simdi_damga,
    sayi_temizle,
    tr_sayi_yaz,
    tr_kucuk,
    barkod_temizle,
    sonraki_fis_no_getir,
    mukerrer_fis_kontrol,
)

try:
    from utils import akilli_kalite_eslestir
except ImportError:
    import difflib
    import re

    def akilli_kalite_eslestir(gelen_kalite, sistem_kalite_listesi, esik=0.78):
        ham = " ".join(str(gelen_kalite or "").strip().split())
        if not ham:
            return "", False
        gecerli = []
        gorulen = set()
        for sk in (sistem_kalite_listesi or []):
            s = " ".join(str(sk or "").strip().split())
            if s and tr_kucuk(s) not in gorulen:
                gorulen.add(tr_kucuk(s))
                gecerli.append(s)
        if not gecerli:
            return ham, False
        for sk in gecerli:
            if tr_kucuk(sk) == tr_kucuk(ham):
                return sk, True

        def _kok(metin):
            tr_map = str.maketrans("çğıöşüâîû", "cgiosuaiu")
            s = re.sub(r"[^\w\s]", " ", tr_kucuk(metin).translate(tr_map))
            ekler = ("likli", "luklu", "lari", "leri", "siz", "suz", "lik", "luk", "lar", "ler", "li", "lu")
            parcalar = []
            for w in s.split():
                for ek in ekler:
                    if w.endswith(ek) and len(w) - len(ek) >= 3:
                        w = w[: -len(ek)]
                        break
                parcalar.append(w)
            return " ".join(parcalar)

        ham_k = _kok(ham)
        en_iyi, en_skor = ham, 0.0
        for sk in gecerli:
            sk_k = _kok(sk)
            if ham_k and sk_k == ham_k:
                return sk, True
            skor = max(
                difflib.SequenceMatcher(None, tr_kucuk(ham), tr_kucuk(sk)).ratio(),
                difflib.SequenceMatcher(None, ham_k, sk_k).ratio() if (ham_k and sk_k) else 0.0,
            )
            if skor > en_skor:
                en_skor, en_iyi = skor, sk
        return (en_iyi, True) if en_skor >= esik else (ham, False)
