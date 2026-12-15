# KecLoad

Windows 10/11 için Türkçe, CustomTkinter tabanlı medya indirme ve dönüştürme yöneticisi. YouTube indirmelerini yetkiniz olan içerikler için kullanın. Yerel dönüştürücü internet bağlantısı gerektirmez.

## Hızlı başlangıç

Python **3.11 veya üzeri** (öneri: 3.12/3.13, python.org dağıtımı ve Tcl/Tk bileşeni), FFmpeg ve FFprobe gerekir. Güncel yt-dlp YouTube desteği için `yt-dlp-ejs` ve desteklenen bir JavaScript ortamı da gerekir. `yt-dlp[default]` EJS paketini kurar; uygulama PATH üzerindeki Deno veya Node.js'i algılar. Deno önerilir. Node.js için yt-dlp'nin desteklediği güncel bir sürüm kullanın.

PowerShell'de proje klasöründe:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

`py` komutu yoksa ilk satırda kurduğunuz Python'un tam yolunu veya çalışan `python` komutunu kullanın. Ortamı etkinleştirmek gerekmez. Sonraki açılışlarda **run_windows.bat** dosyasına çift tıklayabilirsiniz; paketlenmiş sürüm varsa onu açar.

### FFmpeg kurulumu

1. [FFmpeg resmî indirme sayfasını](https://ffmpeg.org/download.html) açın.
2. Windows bağlantıları altında resmî sayfanın yönlendirdiği derlemelerden birini seçin. FFmpeg projesi doğrudan Windows EXE yayımlamaz; sayfa derleyicilere bağlantı verir.
3. Arşivi açıp `ffmpeg.exe` ve `ffprobe.exe` içeren `bin` klasörünü kullanıcı PATH değişkeninize ekleyin.
4. Terminali ve KecLoad'u yeniden açın. Aşağıdaki komutlarla kontrol edin:

```powershell
ffmpeg -version
ffprobe -version
deno --version
# Deno yerine Node.js kullanılıyorsa:
node --version
```

KecLoad eksik FFmpeg'i açılışta/indirme öncesinde kontrol eder; Ayarlar sayfasında durumu ve kurulum yardımını gösterir. Hiçbir EXE veya JavaScript bileşenini otomatik indirmez. [Deno](https://docs.deno.com/runtime/getting_started/installation/) veya [Node.js](https://nodejs.org/en/download) kendi resmî kaynaklarından kurulmalıdır.

## Kullanım

1. Tekli bağlantıyı, birden fazla bağlantıyı veya `youtube.com/playlist?list=...` adresini yapıştırın. TXT içeriği UTF-8/BOM veya Windows Türkçe (CP1254) olabilir; 5 MB sınırı vardır. Bağlantılar satır, boşluk, virgül veya noktalı virgülle ayrılabilir.
2. **Videoları bul** düğmesine basın. Video bağlantısındaki `list=` parametresi tekli videoya indirgenir; tüm liste için açık oynatma listesi adresini kullanın.
3. Tek bağlantı, çoklu bağlantı ve oynatma listesi aynı Ana Sayfa ekranında işlenir. Kuyruktaki kutucukları tıklayarak veya boşluk tuşuyla içerikleri seçin. **Tümünü seç**, tüm sayfalardaki indirme kutucuklarını ve satırları seçer; kaldırma/iptal gibi satır işlemleri tüm seçime uygulanır. **Seçimi kaldır** tüm sayfaları temizler. Çoklu satır işlemleri için Ctrl/Shift de kullanılabilir.
4. MP3/MP4, kalite ve hedef klasörü seçin. **Seçilenleri indir**, analiz bitip seçilmiş hazır içerik bulunduğunda etkinleşir; diğer durumlarda gri ve devre dışıdır. Düğme çıktı ayarlarını seçili, henüz başlamamış içeriklere uygular ve bağlantı girişini **hemen** boşaltır. Böylece indirme sürerken yeni bağlantı ekleyebilirsiniz. Başlatılan işler kuyrukta, adresler **Bağlantılarım** bölümünde kalır.
5. Her satır için durum, süre, biçim ve yüzde; seçili satırın altında hız, boyut ve kalan süre görünür. Bu boyut/hız mevcut kaynak akışına aittir; video ve ses ayrı indiriliyorsa akış değişebilir. İlerleme indirme/dönüştürme aşamalarının yaklaşık göstergesidir. Toplam ilerleme seçili içerikleri eşit ağırlıkla sayar, bayt toplamı değildir.

Kuyruk **100 satırlık sayfalar** kullanır; tümünü seç tüm sayfalara uygulanır. Oynatma listeleri düz girdi olarak akış halinde analiz edilir. Süresi kaynakta varsa gösterilir; eksik süre ve formatlar indirmeden önce çözülür. Erişilemeyen girdiler atlanır, ayrı bir dosyanın hatası diğer indirmeleri durdurmaz. İndirme listesi açık oturum içindir; program kapatılınca kuyruk geri yüklenmez. Tamamlanma/hata/iptal geçmişi kalıcıdır.

**Bağlantılarım**, yazılan/yapıştırılan geçerli YouTube adreslerini, analiz edilen videoları ve oynatma listelerini yerel olarak saklar. Aynı adres farklı yazımlarla tekrar eklense bile tek kayıtta tutulur. Başlık veya URL ile arama yapılabilir; seçilen kayıtlar yeniden ana ekrana eklenebilir veya panoya kopyalanabilir. Önceki indirme geçmişindeki adresler ilk açılışta bir kez içe aktarılır. Bu arşiv geçmişten bağımsızdır; geçmiş temizlendiğinde veya uygulama kapandığında korunur.

Bağlantılarım iki gruba ayrılır: **Tekli bağlantılar** ve **Oynatma listeleri**. Bir liste analiz edildiğinde kaynak liste adresi, başlığı ve videoları liste sırasıyla birlikte kaydedilir. Listeye çift tıklayarak veya **Listeyi aç** ile kaydedilen videolar açılabilir. **İndirmeye hazırla**, seçili tekli adresleri veya liste adreslerini ana ekrana taşıyıp otomatik analiz eder; ardından format/kaliteyi seçerek başlatabilirsiniz. Liste içinde **Tüm listeyi hazırla** kaynak liste adresini, seçili videoları hazırlamak ise yalnızca o video adreslerini kullanır. Kaynak listenin güncel içeriği yeniden analiz edilir; arşivdeki görüntü son kaydedilmiş içeriktir.

**Tümünü seç** ve Ctrl/Shift çoklu seçimle tek ya da toplu silme yapılabilir. Silme düğmesi tek seçimde **Seçileni sil**, çoklu seçimde **Seçilenleri sil** olur. Liste içindeki silme yalnızca o listedeki üyeliği kaldırır. Bir liste silinirse onun arşiv grubu kaldırılır; ayrı tekli olarak veya başka listelerde kaydedilmiş videolar korunur. Medya dosyaları ve indirme geçmişi bu işlemden etkilenmez. Analiz sürerken değişen kayıtların yanlışlıkla silinmemesi için silme düğmesi pasiftir. Önceki sürümden kalan yalnızca video adresi içeren kayıtlar tekli grupta korunur; listeler kaynak liste adresi yeniden analiz edildiğinde içerikleriyle arşivlenir.

**Duraklat** yeni işlerin başlamasını durdurur; hâlihazırda çalışan indirme veya dönüştürmeler tamamlanır. Tek bir dosyayı kesmek için satıra sağ tıklayın veya **Diğer** menüsünden **Bu indirmeyi iptal et** seçeneğini kullanın. Bu işlem o işin yt-dlp ve FFmpeg süreç ağacını sonlandırır, yalnızca o işe ait geçici klasörü temizler. Yeniden deneme indirmeyi baştan başlatır; oturumlar arasında kaldığı yerden devam garantisi yoktur.

**Diğer** menüsündeki **Yeniden dene**, hatalı/iptal edilmiş satırı kendi kayıtlı format ve kalite ayarlarıyla yeniden sıraya alır. Kalite veya hedef değiştirmek için satırı kaldırıp yeniden analiz edin. Ağ tekrar sayısı yt-dlp'nin istek/parça tekrarlarına uygulanır; erişim reddi ve dönüştürme hataları otomatik olarak sonsuz tekrar edilmez.

### MP3, MP4 ve dosya düzeni

- MP3: 128/192/256/320 kbps, varsayılan 192. FFmpeg `libmp3lame` kullanır. Yüksek bit hızı kaynak sesin gerçek kalitesini artırmaz.
- MP3 etiketleri: başlık, kaynakta belirtilmiş sanatçı (yoksa kanal yedeği), albüm ve yıl. Bilinmeyen yıl/album uydurulmaz. **Düzenle** ile indirme öncesinde değiştirilebilir. Uygun YouTube kapakları isteğe bağlı JPEG olarak ID3v2.3 içine gömülür; kapak alınamazsa metin etiketleri ve ses korunur.
- MP4: 360/480/720/1080 veya en iyi mevcut kalite. Kalite, YouTube etiketleri gibi kısa/uzun kenara göre belirlenir; dikey Shorts (1080×1920) ve sinema oranlı (1920×800) videolar da 1080p sayılır. Seçilen kalite bir videoda yoksa o içerik seçimden çıkarılır ve açıklaması gösterilir, diğerleri indirilir. Video ve ses birleştirilir. Varsayılan mod videoyu yeniden kodlamadan taşır, sesi AAC yapar. Kaynak codec'i MP4 kapsayıcısına uygun değilse **H.264/AAC** modunu seçin. Bu mod videoyu da dönüştürür ve daha fazla işlemci/zaman kullanır.
- Her çıktı FFprobe ile ses akışı açısından doğrulanır; MP4 ayrıca video, uyumluluk modu H.264/AAC açısından denetlenir. Doğrulanmamış dosya son hedef adıyla yayımlanmaz.
- Windows geçersiz karakterleri ve aygıt adları temizlenir. MP3 için varsayılan ad **`Şarkı Adı - Sanatçı.mp3`** biçimindedir. Kaynak şarkı/sanatçı bilgisi önceliklidir; yoksa `Sanatçı - Şarkı` biçimindeki video başlığı ayrıştırılır. `Official Video`, `HD` gibi tanıtım ekleri kaldırılır; `Live`, `Remix` gibi sürüm bilgileri ve kullanıcı düzenlemeleri korunur. Belirsiz bilgileri **Düzenle** ile düzeltebilirsiniz. Sade adlarda video kimliği eki kullanılmaz; aynı hedef adı varsa `(2)`, `(3)` eklenir ve üzerine yazılmaz. Ayarlardan sadeleştirme kapatılabilir, dosya adı şablonu değiştirilebilir. MP4 adları `Başlık [video_id].mp4` biçimindedir.
- Oynatma listelerinde dosya adlarına `001`, `002` gibi sıra numarası eklenmez. Kuyruk liste sırasını korur; dosya adı yalnızca seçilen ad şablonundan oluşur.
- Kaynak dosyalar `%LOCALAPPDATA%\KecLoad\temporary` altında işe özel klasörlerde tutulur. Hedefte yalnızca tam dosyayı yayımlamak için kısa süreli özel bir klasör oluşturulur. Normal kapanış/iptal temizlenir. Elektrik kesintisi veya işlemin dışarıdan zorla öldürülmesi artık geçici klasör bırakabilir; uygulama kullanıcı dosyalarını topluca temizlemez.
- Başlangıçta seçilen akışların tahmini boyutuna göre boşluk kontrol edilir: geçici diskte üç katı, hedef diskte 1,2 katı (H.264/AAC modunda iki katı), her birinde en az 64 MB. Bilinmeyen kaynak boyutları için kesin rezervasyon garantisi yoktur. SD kartta FAT32'nin tek dosya sınırı gibi dosya sistemi kısıtları ayrıca geçerlidir.

### Cihaz / SD kart profilleri

Profiller belirli bir marka veya telefon modeline bağlı değildir:

| Profil | Başlangıç ayarı |
| --- | --- |
| Genel MP3 | 192 kbps |
| Telefon / MP3 çalar | 128 kbps |
| Araç multimedya | 192 kbps |
| Yüksek kaliteli ses | 320 kbps |

Profiller MP3, 44,1 kHz stereo, ID3v2.3 etiketleri, sade Latin harfli dosya adları ve isteğe bağlı kategori/sanatçı klasörleri kullanır. Bit hızı elle değiştirilebilir; daha yüksek bit hızı kaynağın gerçek ses kalitesini artırmaz. Hedef olarak kartın klasörünü seçip **Alan bilgisi** ile toplam/kullanılan/boş alanı ve seçili çıktıların tahmini boyutunu kontrol edin. Boyutu kaynaktan alınamayan içerikler ayrıca gösterilir.

Desteklenen format, kart kapasitesi ve dosya sistemi cihaza göre değişir; profiller donanıma özel uyumluluk garantisi vermez. Kart biçimlendirilmez ve mevcut kart dosyaları silinmez.

## Medya Dönüştürücü

Sol menüde **Medya Dönüştürücü**'yü açın. Video, ses, videodan ses çıkarma veya toplu dönüştürme sekmesini seçin. Dosyaları Windows Gezgini'nden bırakın ya da **Dosya ekle** ile seçin. Ortak çıktı biçimi ve hedef klasör üstte yer alır. **Dosyaya özel biçim** ile seçili satırlara ayrı biçim atayabilirsiniz. **Dönüştür** açık sekmedeki hazır dosyaları ayrı dönüştürme kuyruğuna ekler.

| Çıktı | Formatlar |
| --- | --- |
| Video | MP4, MPEG/MPG (MPEG-2 program stream), AVI, MKV, MOV, WEBM, WMV, FLV, 3GP, M4V, TS, GIF |
| Ses | MP3, WAV, FLAC, AAC, M4A, OGG, OPUS, WMA, AIFF |

**Diğer** menüsündeki **Biçim uyumluluğunu göster** kurulu FFmpeg'in kapsayıcı ve kodlayıcılarını geçerli ayarlara ve seçili dosyaya göre gösterir. Otomatik ayarda, dönüştürücü uyumlu akışları kopyalar ve gerektiğinde yeniden kodlar. İşlem ilk video ve ilk ses akışını kullanır. **Ayarlar** üzerinden görüntü oranını koruyan çözünürlük, codec, kalite, bit hızı, kare hızı, kesme, döndürme, sesi kaldırma, örnekleme hızı, kanal, ses seviyesi ve geçişler değiştirilebilir. Sıkıştırma ayarıyla daha küçük çıktı hedeflenebilir. Uygulama sabit bit hızlı MP3 için süre biliniyorsa yaklaşık boyut gösterir.

**Profiller** altında genel Windows, Android, iPhone, eski telefon, TV, web ve FLAC arşiv ayarları bulunur. Geçerli ayarlar özel profil olarak kaydedilebilir. HMD kılavuzu Nokia 105 4G (2023) TA-1551 modelini listeliyor. Modele özel video oynatma formatı, codec ve çözünürlük sınırı doğrulanamadığı için profil pasiftir. [HMD kullanım kılavuzu](https://www.hmd.com/en_int/support/nokia-105-4g-user-guide/keys-and-parts)

GPU seçeneği NVIDIA NVENC, Intel QSV ve AMD AMF kodlayıcılarını kısa bir denemeyle sınar. Uygun donanım kodlayıcısı kullanılamazsa kurulu CPU kodlayıcısına geçer. Dönüştürme tablosunda ilerleme, geçen ve tahmini kalan süre ile hız gösterilir. Başarısız işler aynı ayarlarla yeniden denenebilir. **Ayarları yenile** ile satır yeni ayarlar kullanacak şekilde hazırlanır.

Varsayılan çıkış, indirme ana klasöründeki **Dönüştürülenler** alt klasörüdür. Kaynak dosyanın klasöründen farklı bir hedef seçin. FFprobe kapsayıcıyı, codec'leri, medya paketlerini ve mevcutsa süreyi doğrular. Çakışan çıktı adlarına sıra numarası eklenir. Kuyrukta veya geçmişte tamamlanan bir indirmeyi seçtiğinizde **Dönüştür** menüsünden MP3 ya da MP4 işlemi başlatabilir, başka bir format seçebilir veya dosyayı dönüştürücüde açabilirsiniz.

## Yerel veriler ve gizlilik

- Ayarlar: `%LOCALAPPDATA%\KecLoad\settings.json` (atomik kayıt).
- Özel dönüştürme profilleri `%LOCALAPPDATA%\KecLoad\conversion-profiles.json` dosyasında saklanır. Dönüştürme kuyruğu açık oturumda tutulur.
- Geçmiş: `%LOCALAPPDATA%\KecLoad\history.sqlite3` (SQLite). Son 1.000 kayıt arayüzde gösterilir.
- Bağlantı arşivi: `%LOCALAPPDATA%\KecLoad\links.sqlite3` (SQLite). Bağlantılarım aramalarında son 1.000 eşleşme gösterilir.
- **Geçmişi temizle** düğmesi, uygulama içinde onaylandıktan sonra yalnızca geçmiş kayıtlarını siler. İndirilen dosyalar korunur; yeni indirmelerin geçmişi tutulmaya devam eder. Geçmiş temizlenince geçmişe dayalı yinelenen içerik kontrolü de sıfırlanır.
- Günlük: `%LOCALAPPDATA%\KecLoad\kecload.log` (2 MB × en fazla 4 dosya). URL, başlık ve hata gibi teknik veriler içerebilir; dışarı gönderilmez.
- Test/taşınabilir veri konumu için `KECLOAD_DATA_DIR` ortam değişkeni kullanılabilir.
- yt-dlp medya/analiz için YouTube ve ilgili medya sunucularına, kapak için YouTube görsel sunucularına bağlanır. İsteğe bağlı güncelleme kontrolü yalnızca PyPI sürüm bilgisini okur.
- Parola, çerez dosyası, oturum açma, DRM çözme, proxy veya erişim engeli aşma özelliği sunulmaz.
- Seçili kayıt klasöründe aynı video kimliği/format/kaliteye ait, geçmişte tamamlanmış **ve hâlâ diskte bulunan** çıktı varsa atlanır. Farklı klasör (ör. SD kart) veya sonradan açılan H.264/AAC modu yeniden indirir. Bu kontrol dosya içeriğinin hash'ini veya farklı klasörlerdeki bağımsız arşivleri taramaz.
- Güncelleme düğmesi yt-dlp'nin kurulu sürümünü PyPI ile karşılaştırır. KecLoad için yayımlanmış sürüm sunucusu yoktur; otomatik uygulama güncellemesi yapılmaz.

## Mimari

```text
main.py                    GUI / paketlenmiş worker giriş noktası
kecload/ui.py              CustomTkinter, Treeview, ana iş parçacığında olay işleme
kecload/models.py          Medya, indirme seçenekleri, kuyruk durumları
kecload/urls.py            YouTube URL ayrıştırma ve normalizasyon
kecload/engine.py          yt-dlp, FFmpeg, FFprobe, Mutagen
kecload/converter.py       Yerel medya inceleme, FFmpeg planlama ve çıktı doğrulama
kecload/conversion_queue.py Bağımsız yerel dosya kuyruğu ve iptal
kecload/converter_ui.py    Dönüştürme ekranı, medya ayarları ve cihaz profilleri
kecload/process.py         İzole süreçler, JSONL olay taşıma, süreç ağacı iptali
kecload/windows_job.py     Windows Job Object ile sahip olunan alt süreçlerin yaşam döngüsü
kecload/worker.py          GUI'den bağımsız iş yürütme
kecload/queue_manager.py   Sıralama, eşzamanlılık, seçim, tekrar ve iptal
kecload/storage.py         Atomik ayarlar, SQLite geçmiş, dönen günlük
kecload/links.py           Kalıcı bağlantı arşivi, arama ve geçmişten içe aktarma
kecload/files.py           Güvenli adlar, alan kontrolü, üzerine yazmadan yayımlama
tests/                    Ağsız birim ve süreç testleri
scripts/smoke_ui.py        Ağsız arayüz duman testi
assets/                   Uygulama simgesi ve yan menü logoları
scripts/create_icon.py     Logoları KecLoad_Logo_Paketi.zip içinden assets/ klasörüne alır
KecLoad.spec               Windows onedir paketleme
```

Arka plan işçileri Tk çağırmaz. Analiz olayları sınırlı bir thread-safe kuyruktan, indirme ilerlemesi kilit korumalı durum görüntülerinden ana arayüze aktarılır. İlerleme olayları yaklaşık 150 ms, UI yenilemesi 220 ms ile sınırlıdır. Aynı anda 1–4 indirme çalışır; varsayılan 2. yt-dlp ayrı süreçlerde çalışır. İşçi başlamadan Windows Job Object'e atanır; FFmpeg/JavaScript alt süreçleri bu işin üyesi olur ve iptalde birlikte sonlandırılır. Job handle kapanınca alt süreçler de kapanır; böylece ana uygulama beklenmedik biçimde sonlanırsa işçiler açık kalmaz. Geçmiş yazımları ayrı iş parçacığındadır. Paketlenmiş `--windowed` modunda standart giriş/çıkış bulunmayabileceği için işçi taşıması özel UTF-8 JSONL dosyalarıyla yapılır.

## Testler

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\smoke_ui.py
# EXE oluşturulduktan sonra:
.\.venv\Scripts\python.exe scripts\smoke_package.py
```

Testler gerçek YouTube içeriği indirmez. Çıkarıcı sonuçları kontrollü taklitlerle, yerel dönüştürücü ise FFmpeg ile oluşturulan küçük sentetik dosyalarla sınanır. Ayrıntılı sonuçlar [TEST_REPORT.md](TEST_REPORT.md) dosyasındadır.

Elle uçtan uca kontrol için `python scripts/verify_live_download.py "YOUTUBE_URL"` kullanılabilir. Bu komut **gerçek indirme yapar**; varsayılan MP3/192 kbps çıktısını proje `Downloads` klasörüne kaydeder. `--source` kaynak motoru, aksi halde paketlenmiş EXE'yi kullanır. `--analyze-only` yalnızca analiz eder; `--folder` hedefi değiştirir. Normal otomatik test takımına dahil değildir.

1.0.1 sürümünde analiz ve indirme tek yt-dlp oturumunda yürütülür. Önceki sürümde oturumun yeniden oluşturulması aynı bağlantıda HTTP 403 hatasına yol açabiliyordu. Arka arkaya küçük resim değişiminde oluşabilen Tk görsel hatası da düzeltildi.

1.0.2 sürümünde tek indirme ekranı, sayfalar arasında satır seçimi, analize bağlı başlat düğmesi, indirme sonrası giriş temizliği, geçmiş temizleme, sade şarkı adları ve dört genel cihaz profili eklendi. Mevcut dosyalar otomatik olarak yeniden adlandırılmaz.

1.0.3 sürümünde Bağlantılarım arşivi eklendi; giriş alanı tamamlanmayı beklemeden Başlat'a basıldığı anda hazırlanır. Oynatma listesi dosya numaraları kaldırıldı. Geçmişte tamamlanmış kayıt otomatik seçilir ve Klasörü aç düğmesi yalnızca dosya yolu olan kayıtlarda etkinleşir. Ana ekran başlığı “Medya kütüphaneni oluştur” olarak değiştirildi.

1.0.4 sürümünde bağlantı grupları, kalıcı liste üyelikleri, tüm listeyi/seçili videoları yeniden hazırlama ve tekli/toplu bağlantı silme eklendi. Mevcut bağlantı veritabanı kayıtlar korunarak yükseltilir.

## Windows EXE oluşturma

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\build_windows.bat
```

Çıktı: `dist\KecLoad\KecLoad.exe`. **KecLoad klasörünün tamamını** dağıtın; `.exe` dosyasını tek başına taşımayın. Python kullanıcı bilgisayarında gerekmez; FFmpeg/FFprobe ve Deno veya Node.js PATH üzerinde yine gereklidir. Bu klasörde yer almazlar; hepsini içeren tek dosya için aşağıdaki kurulum dosyasını kullanın. CustomTkinter tema/yazı tipleri, yt-dlp çıkarıcıları ve EJS veri kaynakları spec dosyasına eklenir. Üretilen paket dijital olarak imzalanmaz; bu yüzden başka bilgisayarlarda SmartScreen uyarısı çıkabilir.

### Kurulum dosyası (KecLoad-Kurulum.exe)

```powershell
winget install JRSoftware.InnoSetup
.\build_installer.bat
```

Önce testleri ve `build_windows.bat` derlemesini, ardından `scripts/build_installer.py` dosyasını çalıştırır. Çıktı tek dosyadır: `dist\KecLoad-Kurulum.exe`. Bu bilgisayardaki FFmpeg, FFprobe ve Node.js kopyaları lisans bilgileriyle kuruluma eklenir; hedef bilgisayarda ayrıca kurulmaları gerekmez. Yönetici izni istemez, `%LOCALAPPDATA%\Programs\KecLoad` içine kurulur. Yeni sürüm eskisinin üzerine kurulabilir. Kaldırınca indirilen dosyalar ile `%LOCALAPPDATA%\KecLoad` içindeki ayarlar ve geçmiş korunur. FFmpeg GPL v3 lisanslıdır; kurulum dosyasını herkese açık yayımlamadan önce lisans koşullarını inceleyin.

`requirements-lock.txt`, bu bilgisayarda test edilen sürümlerin tam listesidir (paketleme araçları dahil). Aynı ortamı yeniden kurmak için `python -m pip install -r requirements-lock.txt` kullanılabilir. Güncel yt-dlp/EJS sürümlerini kullanmak için normal requirements dosyasını güncelleyin ve testleri tekrar çalıştırın.

## Kontrol edilen resmî belgeler

- [CustomTkinter paketleme](https://customtkinter.tomschimansky.com/documentation/packaging/): onedir ve kaynak dosyalarının eklenmesi.
- [yt-dlp gömme ve bağımlılıklar](https://github.com/yt-dlp/yt-dlp#embedding-yt-dlp): Python API, format seçimi, ilerleme hook'ları, FFmpeg/EJS/JS gereksinimleri.
- [yt-dlp EJS çalışma ortamı](https://github.com/yt-dlp/yt-dlp/wiki/EJS): Deno/Node gereksinimleri ve yerel bileşenler.
- [FFprobe](https://ffmpeg.org/ffprobe.html): JSON akış inceleme ve codec doğrulama.
- [Mutagen ID3](https://mutagen.readthedocs.io/en/latest/user/id3.html): başlık, sanatçı ve ID3v2.3 kaydı.
- [PyInstaller spec dosyaları](https://pyinstaller.org/en/stable/spec-files.html): veri toplama ve klasör dağıtımı.
