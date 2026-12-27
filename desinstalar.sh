#!/bin/bash
# Remove o relatório de desligamento por completo (um comando, sem sudo).
set -euo pipefail
mkdir -p ~/.local/state/relatorio-sessao
touch ~/.local/state/relatorio-sessao/sem-relatorio
systemctl --user disable --now relatorio-sessao.service 2>/dev/null || true
rm -f ~/.config/systemd/user/relatorio-sessao.service ~/.local/bin/relatorio_sessao.py
systemctl --user daemon-reload
rm -rf ~/.local/state/relatorio-sessao
echo "Relatório de desligamento removido. Relatórios já entregues em ~/Teto/relatorios/ foram mantidos."
