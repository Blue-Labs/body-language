# TLS Certificate & Nginx Reverse Proxy Setup (`bodylanguage.blue-labs.org`)

WebAuthn Passkeys (`navigator.credentials.create` / `get`) and Google OAuth2 strictly require a valid TLS context (`https://`). This guide covers provisioning a Let's Encrypt certificate and configuring Nginx for `bodylanguage.blue-labs.org` on Arch Linux and Ubuntu.

---

## 1. Prerequisites & DNS Configuration

Ensure your DNS provider for `blue-labs.org` has an `A` (and optionally `AAAA`) record pointing `bodylanguage.blue-labs.org` to your router/server WAN IP, and that ports `80/tcp` and `443/tcp` (plus `443/udp` for HTTP/3 QUIC) are forwarded to your Linux server.

```bash
dig +short bodylanguage.blue-labs.org A
```

---

## 2. Install Certbot & Nginx

### On Arch Linux (Kernel 7.2+)
```bash
sudo pacman -Syu nginx certbot certbot-nginx
sudo systemctl enable --now nginx
```

### On Ubuntu
```bash
sudo apt update
sudo apt install -y nginx certbot python3-certbot-nginx
sudo systemctl enable --now nginx
```

---

## 3. Obtain the Let's Encrypt TLS Certificate

Create the ACME challenge webroot directory and request a certificate using ECDSA (`secp384r1`) for optimal TLS 1.3 handshake speed:

```bash
sudo mkdir -p /var/www/letsencrypt

sudo certbot certonly --nginx \
  -d bodylanguage.blue-labs.org \
  --key-type ecdsa \
  --elliptic-curve secp384r1 \
  --agree-tos \
  -m admin@blue-labs.org \
  --non-interactive
```

### Verify Automatic Renewal Timer
```bash
# Arch Linux
sudo systemctl enable --now certbot-renew.timer
sudo systemctl list-timers | grep certbot

# Ubuntu
sudo systemctl status certbot.timer
sudo certbot renew --dry-run
```

---

## 4. Install the Nginx Configuration

Copy `deploy/nginx/bodylanguage.blue-labs.org.conf` to your Nginx configuration directory:

```bash
sudo cp deploy/nginx/bodylanguage.blue-labs.org.conf /etc/nginx/conf.d/bodylanguage.blue-labs.org.conf
sudo nginx -t
sudo systemctl reload nginx
```
