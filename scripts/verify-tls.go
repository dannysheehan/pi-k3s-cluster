// Run with Go 1.25+ to inspect the negotiated hybrid key exchange.
package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"time"
)

var (
	hostname    = flag.String("hostname", "", "Certificate hostname and HTTP Host")
	address     = flag.String("address", "192.168.1.200:443", "LoadBalancer address")
	certificate = flag.String("certificate", "", "Expected leaf certificate PEM")
	key         = flag.String("key", "", "Validate this private key and exit before network checks")
	kubeconfig  = flag.String("kubeconfig", "", "Kubeconfig for checking each Traefik pod")
)

func main() {
	flag.Parse()
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run() error {
	if *hostname == "" || *certificate == "" {
		return errors.New("hostname and certificate are required")
	}
	contents, err := os.ReadFile(*certificate)
	if err != nil {
		return err
	}
	block, _ := pem.Decode(contents)
	if block == nil || block.Type != "CERTIFICATE" {
		return errors.New("expected a PEM certificate")
	}
	leaf, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		return err
	}
	if err := leaf.VerifyHostname(*hostname); err != nil {
		return err
	}
	if time.Now().Before(leaf.NotBefore) || time.Until(leaf.NotAfter) < 21*24*time.Hour {
		return errors.New("certificate must be valid now with at least 21 days remaining")
	}
	if *key != "" {
		if _, err := tls.LoadX509KeyPair(*certificate, *key); err != nil {
			return err
		}
		fmt.Println("PASS certificate hostname, lifetime and private key")
		return nil
	}
	expected := sha256.Sum256(leaf.Raw)
	if err := verifyEndpoint(*address, expected); err != nil {
		return fmt.Errorf("LoadBalancer: %w", err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	output, err := exec.CommandContext(ctx, "kubectl", "--kubeconfig", *kubeconfig, "--request-timeout=10s",
		"-n", "traefik", "get", "pods", "-l", "app.kubernetes.io/name=traefik", "-o", "json").Output()
	if err != nil {
		return fmt.Errorf("get Traefik pods: %w", err)
	}
	var pods struct {
		Items []struct {
			Metadata struct {
				Name              string
				DeletionTimestamp *string
			}
			Status struct {
				Conditions []struct{ Type, Status string }
			}
		}
	}
	if err := json.Unmarshal(output, &pods); err != nil {
		return err
	}
	checked := 0
	for _, pod := range pods.Items {
		if pod.Metadata.DeletionTimestamp != nil {
			continue
		}
		ready := false
		for _, condition := range pod.Status.Conditions {
			if condition.Type == "Ready" && condition.Status == "True" {
				ready = true
			}
		}
		if !ready {
			return fmt.Errorf("Traefik pod %s is not ready", pod.Metadata.Name)
		}
		if err := verifyPod(ctx, pod.Metadata.Name, expected); err != nil {
			return fmt.Errorf("%s: %w", pod.Metadata.Name, err)
		}
		checked++
	}
	if checked < 2 {
		return fmt.Errorf("verified %d ready replicas, expected at least two", checked)
	}
	fmt.Printf("PASS %s and %d replicas serve certificate SHA-256 %x, expires %s\n",
		*hostname, checked, expected, leaf.NotAfter.Format(time.RFC3339))
	return nil
}

func verifyEndpoint(target string, expected [32]byte) error {
	for _, group := range []tls.CurveID{tls.X25519MLKEM768, tls.X25519} {
		if err := verifyHTTPS(target, group, expected); err != nil {
			return err
		}
	}
	conn, err := tls.DialWithDialer(&net.Dialer{Timeout: 5 * time.Second}, "tcp", target, &tls.Config{
		ServerName: *hostname, MinVersion: tls.VersionTLS12, MaxVersion: tls.VersionTLS12,
	})
	if err == nil {
		conn.Close()
		return errors.New("TLS 1.2 was accepted")
	}
	// Only the protocol-version alert proves policy enforcement. Connection
	// errors and certificate failures must fail this negative test.
	if !strings.Contains(err.Error(), "remote error: tls: protocol version not supported") {
		return fmt.Errorf("TLS 1.2 failed without the expected protocol-version alert: %w", err)
	}
	fmt.Printf("PASS %s rejects TLS 1.2\n", target)
	return nil
}

func verifyHTTPS(target string, group tls.CurveID, expected [32]byte) error {
	for _, path := range []string{"/", "/api/healthcheck"} {
		if err := verifyHTTPSPath(target, group, expected, path); err != nil {
			return err
		}
	}
	return nil
}

func verifyHTTPSPath(target string, group tls.CurveID, expected [32]byte, path string) error {
	conn, err := tls.DialWithDialer(&net.Dialer{Timeout: 5 * time.Second}, "tcp", target, &tls.Config{
		ServerName: *hostname, MinVersion: tls.VersionTLS13, MaxVersion: tls.VersionTLS13,
		CurvePreferences: []tls.CurveID{group},
	})
	if err != nil {
		return fmt.Errorf("%s: %w", group, err)
	}
	defer conn.Close()
	state := conn.ConnectionState()
	if state.CurveID != group || sha256.Sum256(state.PeerCertificates[0].Raw) != expected {
		return errors.New("unexpected key exchange or served certificate fingerprint")
	}
	if err := conn.SetDeadline(time.Now().Add(8 * time.Second)); err != nil {
		return err
	}
	request, err := http.NewRequest(http.MethodGet, "https://"+*hostname+path, nil)
	if err != nil {
		return err
	}
	request.Close = true
	if err := request.Write(conn); err != nil {
		return err
	}
	response, err := http.ReadResponse(bufio.NewReader(conn), request)
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return fmt.Errorf("HTTPS %s returned %s", path, response.Status)
	}
	fmt.Printf("PASS %s trusted TLS 1.3 %s and HTTP 200 for %s\n", target, group, path)
	return nil
}

func verifyPod(parent context.Context, name string, expected [32]byte) error {
	ctx, cancel := context.WithTimeout(parent, 30*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "kubectl", "--kubeconfig", *kubeconfig, "-n", "traefik",
		"port-forward", "--address=127.0.0.1", "pod/"+name, ":8443")
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	cmd.Stderr = os.Stderr
	if err := cmd.Start(); err != nil {
		return err
	}
	defer func() { cancel(); _ = cmd.Wait() }()
	scanner := bufio.NewScanner(stdout)
	for scanner.Scan() {
		line := scanner.Text()
		if strings.HasPrefix(line, "Forwarding from 127.0.0.1:") {
			target := strings.Fields(line)[2]
			// Drain subsequent port-forward messages while HTTPS probes run.
			go io.Copy(io.Discard, stdout)
			fmt.Println("Checking replica", name)
			return verifyEndpoint(target, expected)
		}
	}
	return fmt.Errorf("port-forward failed to start: %v", scanner.Err())
}
