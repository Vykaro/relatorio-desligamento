#!/bin/bash
# Instala o relatório de desligamento como serviço de usuário (sem sudo).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p ~/.local/bin ~/.config/systemd/user ~/Teto/relatorios
install -m 755 "$DIR/relatorio_sessao.py" ~/.local/bin/relatorio_sessao.py
install -m 644 "$DIR/relatorio-sessao.service" ~/.config/systemd/user/relatorio-sessao.service
systemctl --user daemon-reload
systemctl --user enable --now relatorio-sessao.service
systemctl --user --no-pager status relatorio-sessao.service | head -n 5
