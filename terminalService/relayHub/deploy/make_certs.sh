#!/bin/bash
# 生成中转 Hub 自用的 TLS 证书（没有域名，直接签给 IP）。
#
# 负责的功能：
# - 建一个长期的自签 CA（10 年），避免每次换证书都要重新给客户端装根证书；
# - 用这个 CA 签一张服务器证书，SAN 里写 IP（Node/curl/Python 都按 IP 校验）；
# - 私钥只给 root + 证书组读；
# - 生成后立刻 `openssl verify` 自检，链不通就直接报错退出（防止把坏证书装上去）。
#
# 为什么要用独立配置文件而不是 -addext：
#   发行版自带的 openssl.cnf 本身会塞一套 v3_ca，再叠 -addext 会写出重复的
#   critical basicConstraints，结果 CA 的 CA:TRUE 解析不出来，客户端一律报
#   「unable to get local issuer certificate」。这里只喂一份干净配置。
#
# 用法（在服务器上）：
#   sudo CERT_GROUP=admin ./make_certs.sh 47.111.64.20 [/etc/synlove-relay/certs]
#
# 产物：
#   ca.crt      根证书，要拷回家里电脑给 Node/Python 信任
#   ca.key      根私钥，签完锁好，别外传
#   server.crt  服务器证书（Hub 用）
#   server.key  服务器私钥（Hub 用）

set -euo pipefail

IP="${1:-}"
if [ -z "$IP" ]; then
  echo "用法：$0 <服务器公网IP> [证书目录]" >&2
  exit 1
fi

DIR="${2:-/etc/synlove-relay/certs}"
mkdir -p "$DIR"
cd "$DIR"

# 已有证书就不覆盖，避免把正在用的证书换掉导致客户端连不上
if [ -f server.crt ] && [ -f server.key ] && [ -f ca.crt ]; then
  echo "已有证书，跳过生成。要重签请先手动删掉 $DIR 下的 ca.* / server.*"
  openssl x509 -in server.crt -noout -subject -dates -ext subjectAltName
  exit 0
fi

CNF="$DIR/openssl.cnf"
cat > "$CNF" <<'EOF'
[req]
distinguished_name = dn
prompt = no

[dn]
C = CN
O = SynLove

[v3_ca]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash

[v3_server]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
EOF

# 1) 根证书
if [ ! -f ca.key ]; then
  openssl genrsa -out ca.key 2048
  openssl req -x509 -new -nodes -key ca.key -sha256 -days 3650 \
    -config "$CNF" -extensions v3_ca \
    -subj "/C=CN/O=SynLove/CN=SynLove Relay Root CA" \
    -out ca.crt
  echo "已生成根证书 ca.crt"
else
  echo "已有 ca.key，沿用原根证书"
fi

# 2) 服务器私钥 + CSR，再用根 CA 签
openssl genrsa -out server.key 2048
openssl req -new -key server.key -config "$CNF" -subj "/C=CN/O=SynLove/CN=$IP" -out server.csr

cat > server.ext <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=IP:$IP
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
EOF

openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
  -days 3650 -sha256 -extfile server.ext -out server.crt

rm -f server.csr server.ext

# 3) 自检：链必须能验通，否则直接失败
if ! openssl verify -CAfile ca.crt server.crt > /dev/null 2>&1; then
  echo "证书链自检失败：openssl verify 不通过，检查 CA 扩展" >&2
  openssl verify -CAfile ca.crt server.crt || true
  exit 2
fi

# 私钥给 root:证书组读（服务以非 root 跑，需要能读），不给其他人
chmod 640 ca.key server.key
chmod 644 ca.crt server.crt
if [ -n "${CERT_GROUP:-}" ]; then
  chgrp "$CERT_GROUP" ca.key server.key
fi

echo
echo "=== 服务器证书 ==="
openssl x509 -in server.crt -noout -subject -issuer -dates -ext subjectAltName
echo "=== 链自检 ==="
openssl verify -CAfile ca.crt server.crt
echo "=== 根证书指纹（客户端比对用） ==="
openssl x509 -in ca.crt -noout -fingerprint -sha256
echo
echo "证书目录：$DIR"
