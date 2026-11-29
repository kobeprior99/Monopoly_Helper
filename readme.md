# Monopoly Bank
 
A phone-friendly banking helper for Monopoly game night. Everyone opens a web page on their own phone, joins with their name, and tracks their cash, so nobody needs paper money or a human banker.
 
It is a single Python file with no dependencies. One person runs it on a laptop, and everyone else connects from their phone's browser.
 
## Requirements
 
- **Python 3.8 or newer**
- **No packages to install.** It uses only the Python standard library.
- **A shared network.** All players' phones and the computer running the server must be on the same Wi-Fi.
- **A modern phone browser** (Safari, Chrome, etc.).
- *Optional:* [`cloudflared`](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) if you want people who are not on your Wi-Fi to join over the internet.
Check your Python version with:
 
```bash
python3 --version
```
 
## How to run
 
1. Save the script as `monopoly_bank.py`.
2. Start the server:
```bash
python3 monopoly_bank.py
```
 
3. The terminal prints something like:
```
Monopoly Bank is running.
  Everyone on your Wi-Fi opens:  http://192.168.1.42:8000
  On this computer:              http://localhost:8000
```
 
4. Everyone on the same Wi-Fi opens the `http://<your-ip>:8000` address on their phone, enters a name, and taps **Join game**.
5. Press `Ctrl+C` in the terminal to stop the server when the game is over.
### Options
 
| Option | Description |
| --- | --- |
| `--port 9000` | Run on a different port (default is `8000`). |
| `--reset-password secret` | Require a password before anyone can reset the game. |
 
You can also set the reset password with an environment variable instead of a flag:
 
```bash
MONOPOLY_RESET_PASSWORD=secret python3 monopoly_bank.py
```
 
Example with both options:
 
```bash
python3 monopoly_bank.py --port 9000 --reset-password secret
```
 
### Playing over the internet (optional)
 
If some players are not on your Wi-Fi, open a second terminal while the server is running and start a Cloudflare tunnel:
 
```bash
cloudflared tunnel --url http://localhost:8000
```
 
Use the port you chose if it is not 8000. `cloudflared` prints a public `https://...trycloudflare.com` link you can send to remote players. Anyone with that link can join the game, so consider using `--reset-password` when you do this.
 
## What it does
 
Each player gets a personal screen showing their cash and one-tap buttons for the common Monopoly money moves. Everyone's screen updates automatically about every 1.5 seconds, so balances stay in sync across all phones.
 
### Starting the game
 
- Players join by entering a name (up to 20 characters) and receive **$1,500**.
- If someone closes their browser and rejoins with the same name, they get their existing account back instead of a new one.
### Quick actions
 
| Button | Effect |
| --- | --- |
| **Pass Go** | Collect **$200** from the bank. |
| **Land on Go** | Collect **$400** from the bank. |
| **Pay income tax** | Pay 10% of your current cash, capped at **$300**. The money goes into the Free Parking pot. |
| **Land on Free Parking** | Collect the entire Free Parking pot. |
 
### Other payments
 
- **Pay the bank:** Enter any amount for property, houses, or mortgage fees.
- **Pay a player:** Pick another player and an amount for rent and deals.
- **Chance and fines:**
  - **Pay Free Parking** sends the amount into the Free Parking pot.
  - **Collect from bank** adds the amount to your cash.
### Shared information
 
- **Players:** a list of everyone's current balance, with you highlighted.
- **Free Parking pot:** the current total in the pot.
- **Recent moves:** a log of the latest transactions with timestamps, newest first.
### Safety features
 
- **Undo my last move:** reverses your most recent transaction.
- **No overdrafts:** a payment that is more than your balance is rejected.
- **Input checks:** amounts must be more than $0 and no more than $1,000,000.
- **Reset game for everyone:** clears all players, money, and history. It asks for confirmation, or for the password if one was set.


## Customizing the rules
 
The house rules are constants at the top of `monopoly_bank.py`. Edit them and restart the server:
 
```python
START_MONEY = 1500   # cash each player starts with
PASS_GO = 200        # reward for passing Go
LAND_GO = 400        # reward for landing on Go
TAX_RATE = 0.10      # income tax as a fraction of current cash
TAX_CAP = 300        # maximum income tax
```
 
The income tax button's preview amount in the browser uses a hardcoded `0.1` in the page's JavaScript (the `taxAmt` line). If you change `TAX_RATE`, update that value too so the button preview matches what is actually charged.
 
## Troubleshooting
 
- **Phones can't reach the page:** Make sure the phones and the computer are on the same network. Guest Wi-Fi networks often block devices from talking to each other. Also check that your computer's firewall allows incoming connections to Python on the chosen port.
- **The printed IP address looks wrong:** Find your computer's local IP address manually and use `http://<that-ip>:8000`.
- **"Address already in use":** Another program is using that port. Run with `--port 9000` (or any free port).
- **"You are not in this game":** The game was reset. Rejoin with your name.
## Notes and limitations
 
- **Game state lives in memory only.** Stopping or restarting the server erases the game.
- **No accounts or login.** Anyone who can reach the page can join, and anyone who types an existing player's name takes over that account. This is meant for a trusted family game, not for the open internet.
- **Plain HTTP on the local network.** Traffic is not encrypted unless you use the Cloudflare tunnel, which provides HTTPS.
- The server listens on all network interfaces (`0.0.0.0`) so phones can connect.
- The log shows the 30 most recent moves, and undo history keeps the latest 200.
 
## Support me 
https://buymeacoffee.com/kobeprior
Any little bit helps
