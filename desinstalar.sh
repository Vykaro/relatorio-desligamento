#!/bin/bash
# Remove o Tot por completo (um comando, sem sudo).
set -euo pipefail
mkdir -p ~/.local/state/tot
touch ~/.local/state/tot/sem-tot
systemctl --user disable --now tot.service 2>/dev/null || true
systemctl --user disable --now relatorio-sessao.service 2>/dev/null || true
rm -f ~/.config/systemd/user/tot.service ~/.local/bin/tot.py ~/.config/systemd/user/relatorio-sessao.service ~/.local/bin/relatorio_sessao.py
systemctl --user daemon-reload
rm -rf ~/.local/state/tot ~/.local/state/relatorio-sessao
echo "Tot removido. Relatórios já entregues em ~/Teto/relatorios/ foram mantidos."
