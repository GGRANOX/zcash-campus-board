# Narration script

Read along with the silent video `zcash-campus-board-demo.mp4`. Each line matches the caption on screen at that time; a calm pace of about 150 words per minute fits.

- **0:00–0:07** This is Zcash Campus Board: an invite-only anonymous board for students, where every post, private message and tip travels inside a shielded Zcash transaction.
- **0:07–0:19** Students join with a one-time invite and the anchor of a secret hash chain. Each post reveals the next link, which only its owner can compute. Private messages and tips go through the board to a private inbox, and anyone can audit the board.
- **0:19–0:24** Only students with a one-time invite can join. The board stores just the hash of each code.
- **0:24–0:31** Each client makes a secret hash chain; the pseudonym comes from its last link. Joining is one shielded transaction.
- **0:31–0:36** The board accepts the invites and welcomes members in their own wallets.
- **0:36–0:39** Mallory reuses Alice's invite code: rejected, each invite works once.
- **0:39–0:43** Posts and replies appear under pseudonyms, never under names or addresses.
- **0:43–0:49** A post carries the next link of the author's chain and 0.0001 TAZ postage against spam.
- **0:49–0:54** The board checks that the link hashes to the previous one, then publishes the post.
- **0:54–0:58** Bob and Alice reply in threads. Every reply is its own shielded transaction.
- **0:58–1:04** The public page after scene 2. Each post shows its pseudonym and a check mark: the page re-verifies every chain link in your browser.
- **1:04–1:10** Bob wants to talk to the author of p1 privately, without knowing who that is.
- **1:10–1:15** The board forwards it to the author's private inbox. Recipient and text are never published.
- **1:15–1:22** Alice reads it in her own wallet and answers Bob's pseudonym the same way. Neither learns the other's address.
- **1:22–1:31** Anonymous tips: Carol thanks Alice for her answer with 0.01 TAZ. The tip carries no chain link, so not even the board knows who sent it.
- **1:31–1:36** The board forwards the value to the author's private inbox and keeps only one fee.
- **1:36–1:40** Alice receives 0.0099 TAZ and the note. Neither side learns the other's address.
- **1:40–1:45** Attacks. Carol copies Alice's public token from p1 and tries to post as Alice.
- **1:45–1:49** Rejected: each link works once, and older links can't follow newer ones.
- **1:49–1:54** She invents a token: rejected, making the next link would mean inverting SHA-256.
- **1:54–1:59** Bob posts without postage: rejected, and he gets a private notice in his wallet.
- **1:59–2:03** Anyone can audit the board: every post must be backed by its author's chain.
- **2:03–2:07** Alice's client also checks the board shows exactly what she sent.
- **2:07–2:12** Now a dishonest operator invents a post as Alice and edits Carol's question.
- **2:12–2:17** The same audit catches both. Not even the operator can put words in your mouth.
- **2:17–2:21** A moderator hides an off-topic post.
- **2:21–2:23** The text disappears, but its chain record stays public, so the audit still passes.
- **2:23–2:29** The page at the end: the tip counter on Alice's answer, the hidden post, and the audit passing in the browser.
- **2:34–2:44** Here is Alice's first post as any other node sees it: no transparent inputs or outputs, two Orchard actions, and only the fee is public. The text, the token, the postage and both sides are encrypted.
- **2:44–2:50** 35 unit tests cover invites, the hash-chain pseudonyms, private messages, tips, postage, rate limits, moderation and the audit.
- **2:50–2:56** Zcash Campus Board: speak freely on campus. Nobody can forge you, and nobody learns your address. The code is on GitHub.
