package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"io"
	"log"
	"math/big"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestVerifyEndpoint(t *testing.T) {
	privateKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	cert := &x509.Certificate{
		SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "canary.example"},
		DNSNames: []string{"canary.example"}, NotBefore: time.Now().Add(-time.Hour),
		NotAfter:              time.Now().Add(30 * 24 * time.Hour),
		KeyUsage:              x509.KeyUsageCertSign | x509.KeyUsageDigitalSignature,
		ExtKeyUsage:           []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		BasicConstraintsValid: true, IsCA: true,
	}
	der, err := x509.CreateCertificate(rand.Reader, cert, cert, &privateKey.PublicKey, privateKey)
	if err != nil {
		t.Fatal(err)
	}
	rootFile := filepath.Join(t.TempDir(), "root.pem")
	if err := os.WriteFile(rootFile, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("SSL_CERT_FILE", rootFile)
	*hostname = "canary.example"
	pair := tls.Certificate{Certificate: [][]byte{der}, PrivateKey: privateKey}
	expected := sha256.Sum256(der)
	start := func(minVersion uint16, healthStatus int) string {
		t.Helper()
		listener, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{
			MinVersion: minVersion, Certificates: []tls.Certificate{pair},
		})
		if err != nil {
			t.Fatal(err)
		}
		server := &http.Server{
			Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == "/api/healthcheck" {
					w.WriteHeader(healthStatus)
					return
				}
				w.WriteHeader(http.StatusOK)
			}),
			ErrorLog: log.New(io.Discard, "", 0), ReadHeaderTimeout: 5 * time.Second,
		}
		go server.Serve(listener)
		t.Cleanup(func() { _ = server.Close() })
		return listener.Addr().String()
	}
	strict := start(tls.VersionTLS13, http.StatusOK)
	if err := verifyEndpoint(strict, expected); err != nil {
		t.Fatalf("TLS 1.3 canary must pass: %v", err)
	}
	hostRejected := start(tls.VersionTLS13, http.StatusBadRequest)
	if err := verifyHTTPS(hostRejected, tls.X25519MLKEM768, expected); err == nil || !strings.Contains(err.Error(), "HTTPS /api/healthcheck returned 400") {
		t.Fatalf("must reject an API host validation failure even when the page returns 200: %v", err)
	}
	compatible := start(tls.VersionTLS12, http.StatusOK)
	if err := verifyEndpoint(compatible, expected); err == nil || !strings.Contains(err.Error(), "TLS 1.2 was accepted") {
		t.Fatalf("must detect TLS 1.2 acceptance: %v", err)
	}
	if err := verifyHTTPS(strict, tls.X25519MLKEM768, [32]byte{}); err == nil {
		t.Fatal("must reject an unexpected certificate fingerprint")
	}
	*hostname = "wrong.example"
	if err := verifyHTTPS(strict, tls.X25519MLKEM768, expected); err == nil {
		t.Fatal("must reject certificate hostname mismatch")
	}
	*hostname = "canary.example"
}
