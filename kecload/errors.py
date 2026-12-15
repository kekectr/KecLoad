import errno


def friendly_error(error) -> str:
    text = str(error)
    low = text.lower()
    if isinstance(error, PermissionError) or "permission denied" in low or "access is denied" in low:
        return "Bu klasöre yazma izni yok. Başka bir kayıt klasörü seçin."
    if getattr(error, "errno", None) == errno.ENOSPC or "no space" in low or "disk full" in low:
        return "Diskte yeterli boş alan yok. Kayıt konumunu veya kaliteyi değiştirin."
    mappings = [
        (("http error 403", "403: forbidden"), "YouTube medya isteğini reddetti (HTTP 403). Bağlantıyı yeniden analiz edip güncel KecLoad sürümüyle deneyin."),
        (("ffmpeg", "ffprobe"), "FFmpeg / FFprobe bulunamadı veya medya işlemi başarısız. Ayarlardaki kurulum yardımını kontrol edin."),
        (("not a bot",), "YouTube bot doğrulaması istiyor; videoda sorun olmayabilir. Bir süre bekleyin, VPN kullanıyorsanız kapatın ve aynı anda indirilen dosya sayısını azaltıp yeniden deneyin."),
        (("private video", "sign in", "login required", "members-only", "age-restricted"), "İçerik özel, yaş kısıtlı veya oturum gerektiriyor. Bu içerik indirilemiyor."),
        (("unavailable", "removed", "not found", "does not exist"), "Video bulunamadı veya erişime kapalı."),
        (("requested format", "no video formats", "çözünürlük"), "Seçilen çözünürlük bu içerikte yok. Analizi yenileyin veya başka kalite seçin."),
        (("timed out", "network", "connection", "resolve", "urlopen", "http error 5"), "Ağ bağlantısı kurulamadı. İnternetinizi kontrol edip yeniden deneyin."),
        (("drm",), "DRM korumalı içerikler desteklenmiyor."),
        (("javascript", "challenge", "nsig", "ejs"), "YouTube doğrulaması çözülemedi. yt-dlp, EJS ve JavaScript çalışma ortamını güncelleyin."),
    ]
    for terms, message in mappings:
        if any(term in low for term in terms):
            return message
    if isinstance(error, ValueError):
        return text[:500]
    return "İşlem tamamlanamadı. Yeniden deneyin; teknik ayrıntılar günlük dosyasında."
