import requests

def test_jina_reader(target_url):
    print(f"Mencoba mengekstrak konten dari:\n{target_url}\n")
    
    # Menambahkan URL target di belakang endpoint Jina Reader
    jina_api_url = f"https://r.jina.ai//{target_url}"
    
    # Header opsional (Jina secara default mengembalikan Markdown, tapi kita pastikan)
    headers = {
        "Accept": "text/plain" 
    }
    
    try:
        # Timeout diset 15 detik karena scraping kadang butuh waktu
        response = requests.get(jina_api_url, headers=headers, timeout=15)
        
        # Jika berhasil (HTTP 200 OK)
        if response.status_code == 200:
            print("[BERHASIL] Teks berhasil diekstrak!\n")
            print("=" * 50)
            
            hasil_teks = response.text
            
            # Kita print 700 karakter pertama saja agar terminal tidak penuh
            print(hasil_teks)
            print("\n...\n[LANJUTAN TEKS DIPOTONG]")
            print("=" * 50)
            
            print(f"Total panjang teks yang didapat: {len(hasil_teks)} karakter")
            return hasil_teks
            
        else:
            print(f"[GAGAL] Server merespons dengan kode: {response.status_code}")
            print("Pesan error:", response.text)
            return None
            
    except requests.exceptions.RequestException as e:
        print(f"[ERROR] Terjadi masalah koneksi atau timeout: {e}")
        return None

# ==========================================
# BLOK PENGUJIAN (TESTING)
# ==========================================
if __name__ == "__main__":
    # Masukkan URL berita finansial atau saham di sini (pastikan URL langsung, bukan GNews)
    # Contoh di bawah menggunakan URL Detik Finance
    sample_url = "https://finance.detik.com/bursa-dan-valas/d-7205832/ihsg-diprediksi-menguat-hari-ini"
    
    test_jina_reader(sample_url)