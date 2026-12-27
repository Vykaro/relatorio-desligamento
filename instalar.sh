#!/bin/bash
# Instala o Tot (o escriba da sessão do PC) como serviço de usuário (sem sudo).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p ~/.local/bin ~/.config/systemd/user ~/Teto/relatorios
install -m 755 "$DIR/tot.py" ~/.local/bin/tot.py
install -m 644 "$DIR/tot.service" ~/.config/systemd/user/tot.service
systemctl --user daemon-reload
systemctl --user enable --now tot.service
systemctl --user --no-pager status tot.service | head -n 5
