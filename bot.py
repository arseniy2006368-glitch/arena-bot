import asyncio
import random
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
import aiosqlite
from aiohttp import web
import json

import os
TOKEN = os.environ.get("TOKEN", "твой_реальный_токен")
ADMIN_ID = 612006031

bot = Bot(token=TOKEN)
dp = Dispatcher()
queue = []
active_battles = {}

PERKS = {
    "shield": {"name": "🛡 Железный блок", "desc": "Блок побеждает при ничье в раунде", "cost": 50},
    "fury": {"name": "⚔️ Ярость", "desc": "Атака наносит двойное очко при победе", "cost": 75},
    "lucky": {"name": "🍀 Удача", "desc": "10% шанс автопобеды в раунде", "cost": 60},
    "armor": {"name": "🦾 Броня", "desc": "Первое поражение в бою не считается", "cost": 100},
}

async def init_db():
    async with aiosqlite.connect("arena.db") as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS players (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                rating INTEGER DEFAULT 1000,
                wins INTEGER DEFAULT 0,
                losses INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS perks (
                user_id INTEGER,
                perk_id TEXT,
                PRIMARY KEY (user_id, perk_id)
            )
        """)
        await db.commit()

async def get_player(user_id):
    async with aiosqlite.connect("arena.db") as db:
        cursor = await db.execute("SELECT user_id, username, rating, wins, losses FROM players WHERE user_id = ?", (user_id,))
        return await cursor.fetchone()

async def get_perks(user_id):
    async with aiosqlite.connect("arena.db") as db:
        cursor = await db.execute("SELECT perk_id FROM perks WHERE user_id = ?", (user_id,))
        rows = await cursor.fetchall()
        return [r[0] for r in rows]

async def update_rating(winner_id, loser_id):
    async with aiosqlite.connect("arena.db") as db:
        cur = await db.execute("SELECT rating FROM players WHERE user_id = ?", (winner_id,))
        winner_rating = (await cur.fetchone())[0]
        cur = await db.execute("SELECT rating FROM players WHERE user_id = ?", (loser_id,))
        loser_rating = (await cur.fetchone())[0]
        expected = 1 / (1 + 10 ** ((loser_rating - winner_rating) / 400))
        change = round(32 * (1 - expected))
        await db.execute("UPDATE players SET rating = rating + ?, wins = wins + 1 WHERE user_id = ?", (change, winner_id))
        await db.execute("UPDATE players SET rating = rating - ?, losses = losses + 1 WHERE user_id = ?", (change, loser_id))
        await db.commit()
        return change

def get_league(rating):
    if rating >= 1400: return "💎 Алмаз"
    elif rating >= 1200: return "🥇 Золото"
    elif rating >= 1100: return "🥈 Серебро"
    return "🥉 Бронза"

def battle_keyboard(battle_id, user_id):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚔️ Атака", callback_data=f"move:{battle_id}:{user_id}:attack"),
        InlineKeyboardButton(text="🛡 Блок", callback_data=f"move:{battle_id}:{user_id}:block"),
        InlineKeyboardButton(text="⚡ Удар", callback_data=f"move:{battle_id}:{user_id}:special"),
    ]])

def resolve_round(move1, move2):
    table = {
        ("attack", "block"): 2, ("attack", "special"): 1,
        ("block", "attack"): 1, ("block", "special"): 2,
        ("special", "attack"): 2, ("special", "block"): 1,
    }
    return table.get((move1, move2), 0)

def move_emoji(move):
    return {"attack": "⚔️ Атака", "block": "🛡 Блок", "special": "⚡ Удар"}.get(move, move)

def round_text(move1, move2, result, name1, name2):
    m1, m2 = move_emoji(move1), move_emoji(move2)
    if result == 0:
        return f"{m1} vs {m2}\n🤝 Ничья в раунде!"
    winner = name1 if result == 1 else name2
    descriptions = {
        ("attack", "special"): "⚔️ Атака пробила удар!",
        ("special", "attack"): "⚡ Удар уклонился от атаки!",
        ("block", "attack"): "🛡 Блок отразил атаку!",
        ("attack", "block"): "⚔️ Атака сломила блок!",
        ("special", "block"): "⚡ Удар пробил блок!",
        ("block", "special"): "🛡 Блок поглотил удар!",
    }
    desc = descriptions.get((move1, move2) if result == 1 else (move2, move1), "Победа в раунде!")
    return f"{m1} vs {m2}\n{desc}\n🏅 Побеждает *{winner}*!"

# ── API ENDPOINTS ──

async def api_player(request):
    user_id = request.rel_url.query.get("user_id")
    if not user_id:
        return web.json_response({"error": "no user_id"}, status=400)
    player = await get_player(int(user_id))
    if not player:
        return web.json_response({"error": "not found"}, status=404)
    perks = await get_perks(int(user_id))
    return web.json_response({
        "user_id": player[0],
        "username": player[1],
        "rating": player[2],
        "wins": player[3],
        "losses": player[4],
        "league": get_league(player[2]),
        "perks": perks
    }, headers={"Access-Control-Allow-Origin": "*"})

async def api_leaderboard(request):
    async with aiosqlite.connect("arena.db") as db:
        cursor = await db.execute("SELECT user_id, username, rating, wins, losses FROM players ORDER BY rating DESC LIMIT 10")
        players = await cursor.fetchall()
    result = []
    for p in players:
        result.append({
            "user_id": p[0], "username": p[1], "rating": p[2],
            "wins": p[3], "losses": p[4], "league": get_league(p[2])
        })
    return web.json_response(result, headers={"Access-Control-Allow-Origin": "*"})

async def start_api():
    app = web.Application()
    app.router.add_get("/player", api_player)
    app.router.add_get("/leaderboard", api_leaderboard)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", 8080)
    await site.start()
    print("✅ API запущен на порту 8080")

# ── КОМАНДЫ ──

@dp.message(Command("start"))
async def start(message: types.Message):
    user_id = message.from_user.id
    username = message.from_user.username or message.from_user.first_name
    async with aiosqlite.connect("arena.db") as db:
        existing = await db.execute("SELECT user_id FROM players WHERE user_id = ?", (user_id,))
        player = await existing.fetchone()
        if not player:
            await db.execute("INSERT INTO players (user_id, username) VALUES (?, ?)", (user_id, username))
            await db.commit()
            text = f"⚔️ Добро пожаловать в *ARENA*, {username}!\nРейтинг: 1000 🏆"
        else:
            text = f"⚔️ С возвращением, {username}!"
    await message.answer(
        text + "\n\n/fight — найти соперника\n/profile — профиль\n/shop — магазин перков\n/leaderboard — топ",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🎮 Открыть Арену",
                web_app=WebAppInfo(url="https://arseniy2006368-glitch.github.io/arena-pvp/")
            )
        ]])
    )

@dp.message(Command("profile"))
async def profile(message: types.Message):
    player = await get_player(message.from_user.id)
    if not player:
        await message.answer("Сначала напиши /start")
        return
    _, username, rating, wins, losses = player
    total = wins + losses
    winrate = round(wins / total * 100) if total > 0 else 0
    perks = await get_perks(message.from_user.id)
    perk_text = ""
    if perks:
        perk_text = "\n🔮 Перки: " + ", ".join(PERKS[p]["name"] for p in perks if p in PERKS)
    await message.answer(
        f"👤 *{username}*\n━━━━━━━━━━━━━\n"
        f"🏆 Рейтинг: *{rating}*\n"
        f"🎖 Лига: {get_league(rating)}\n"
        f"✅ Побед: {wins}\n❌ Поражений: {losses}\n📊 Винрейт: {winrate}%" + perk_text,
        parse_mode="Markdown"
    )

@dp.message(Command("leaderboard"))
async def leaderboard(message: types.Message):
    async with aiosqlite.connect("arena.db") as db:
        cursor = await db.execute("SELECT username, rating, wins FROM players ORDER BY rating DESC LIMIT 10")
        players = await cursor.fetchall()
    text = "🏆 *ТОП ИГРОКОВ*\n━━━━━━━━━━━━━\n"
    medals = ["🥇", "🥈", "🥉"]
    for i, (username, rating, wins) in enumerate(players):
        medal = medals[i] if i < 3 else f"{i+1}."
        text += f"{medal} {username} — {rating} ⭐ ({wins}W)\n"
    await message.answer(text, parse_mode="Markdown")

@dp.message(Command("addrating"))
async def add_rating(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("❌ Нет доступа.")
        return
    parts = message.text.split()
    if len(parts) != 2 or not parts[1].lstrip('-').isdigit():
        await message.answer("Использование: /addrating 500")
        return
    amount = int(parts[1])
    async with aiosqlite.connect("arena.db") as db:
        await db.execute("UPDATE players SET rating = rating + ? WHERE user_id = ?", (amount, ADMIN_ID))
        await db.commit()
    player = await get_player(ADMIN_ID)
    sign = "+" if amount >= 0 else ""
    await message.answer(f"✅ Рейтинг изменён на {sign}{amount}\nТекущий: *{player[2]}*", parse_mode="Markdown")

@dp.message(Command("shop"))
async def shop(message: types.Message):
    player = await get_player(message.from_user.id)
    if not player:
        await message.answer("Сначала напиши /start")
        return
    owned = await get_perks(message.from_user.id)
    text = f"🏪 *МАГАЗИН ПЕРКОВ*\nТвой рейтинг: *{player[2]}* ⭐\n━━━━━━━━━━━━━\n\n"
    buttons = []
    for perk_id, perk in PERKS.items():
        status = "✅ Куплено" if perk_id in owned else f"Цена: {perk['cost']} ⭐"
        text += f"{perk['name']}\n_{perk['desc']}_\n{status}\n\n"
        if perk_id not in owned:
            buttons.append([InlineKeyboardButton(
                text=f"Купить {perk['name']} — {perk['cost']}⭐",
                callback_data=f"buy:{perk_id}"
            )])
    await message.answer(text, parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None)

@dp.callback_query(F.data.startswith("buy:"))
async def buy_perk(callback: types.CallbackQuery):
    perk_id = callback.data.split(":")[1]
    user_id = callback.from_user.id
    perk = PERKS.get(perk_id)
    if not perk:
        await callback.answer("Перк не найден.", show_alert=True)
        return
    player = await get_player(user_id)
    owned = await get_perks(user_id)
    if perk_id in owned:
        await callback.answer("Уже куплено!", show_alert=True)
        return
    if player[2] < perk["cost"]:
        await callback.answer(f"Недостаточно рейтинга! Нужно {perk['cost']} ⭐", show_alert=True)
        return
    async with aiosqlite.connect("arena.db") as db:
        await db.execute("UPDATE players SET rating = rating - ? WHERE user_id = ?", (perk["cost"], user_id))
        await db.execute("INSERT INTO perks (user_id, perk_id) VALUES (?, ?)", (user_id, perk_id))
        await db.commit()
    await callback.answer(f"✅ {perk['name']} куплен!")
    await callback.message.edit_text(
        f"✅ Ты купил *{perk['name']}*!\n_{perk['desc']}_\n\nРейтинг списан: -{perk['cost']} ⭐",
        parse_mode="Markdown"
    )

@dp.message(Command("fight"))
async def fight(message: types.Message):
    user_id = message.from_user.id
    player = await get_player(user_id)
    if not player:
        await message.answer("Сначала напиши /start")
        return
    if user_id in active_battles:
        await message.answer("⚔️ Ты уже в бою!")
        return
    if user_id in queue:
        await message.answer("🔍 Уже ищешь соперника...")
        return
    if queue:
        opponent_id = queue.pop(0)
        opponent = await get_player(opponent_id)
        battle_id = f"{min(user_id, opponent_id)}_{max(user_id, opponent_id)}"
        battle = {
            "id": battle_id,
            "players": [user_id, opponent_id],
            "usernames": [player[1], opponent[1]],
            "scores": [0, 0],
            "round": 1,
            "moves": {},
            "armor_used": {user_id: False, opponent_id: False},
        }
        active_battles[user_id] = battle
        active_battles[opponent_id] = battle
        for pid, opp in [(user_id, opponent), (opponent_id, player)]:
            await bot.send_message(pid,
                f"⚔️ *БОЙ НАЧАЛСЯ!*\n"
                f"Соперник: *{opp[1]}* (рейтинг {opp[2]}) {get_league(opp[2])}\n\n"
                f"🔴 *Раунд 1 из 3* — выбери действие:",
                parse_mode="Markdown",
                reply_markup=battle_keyboard(battle_id, pid)
            )
    else:
        queue.append(user_id)
        await message.answer("🔍 Ищем соперника... Ожидай!\n\nКак только кто-то напишет /fight — бой начнётся.")

@dp.callback_query(F.data.startswith("move:"))
async def handle_move(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    battle_id, user_id_str, move = parts[1], parts[2], parts[3]
    user_id = int(user_id_str)
    if callback.from_user.id != user_id:
        await callback.answer("Это не твоя кнопка!", show_alert=True)
        return
    battle = active_battles.get(user_id)
    if not battle:
        await callback.answer("Бой уже завершён.", show_alert=True)
        return
    if user_id in battle["moves"]:
        await callback.answer("Ты уже выбрал!", show_alert=True)
        return
    battle["moves"][user_id] = move
    await callback.answer(f"Выбрано: {move_emoji(move)}")
    await callback.message.edit_reply_markup(reply_markup=None)
    await bot.send_message(user_id, f"✅ Ты выбрал *{move_emoji(move)}* — ждём соперника...", parse_mode="Markdown")

    p1, p2 = battle["players"]
    if p1 in battle["moves"] and p2 in battle["moves"]:
        move1 = battle["moves"][p1]
        move2 = battle["moves"][p2]
        perks1 = await get_perks(p1)
        perks2 = await get_perks(p2)

        if "lucky" in perks1 and random.random() < 0.1:
            result = 1
        elif "lucky" in perks2 and random.random() < 0.1:
            result = 2
        else:
            result = resolve_round(move1, move2)

        if result == 0:
            if "shield" in perks1: result = 1
            elif "shield" in perks2: result = 2

        score_add1 = 0
        score_add2 = 0
        if result == 1:
            score_add1 = 2 if "fury" in perks1 else 1
        elif result == 2:
            score_add2 = 2 if "fury" in perks2 else 1

        round_result = round_text(move1, move2, result, battle["usernames"][0], battle["usernames"][1])

        if result == 2 and "armor" in perks1 and not battle["armor_used"][p1]:
            battle["armor_used"][p1] = True
            score_add2 = 0
            round_result += "\n🦾 *Броня поглотила удар!*"
        elif result == 1 and "armor" in perks2 and not battle["armor_used"][p2]:
            battle["armor_used"][p2] = True
            score_add1 = 0
            round_result += "\n🦾 *Броня поглотила удар!*"

        battle["scores"][0] += score_add1
        battle["scores"][1] += score_add2

        rnd = battle["round"]
        s1, s2 = battle["scores"]
        name1, name2 = battle["usernames"]
        score_line = f"📊 Счёт: *{name1}* {s1} — {s2} *{name2}*"
        battle["moves"] = {}
        battle["round"] += 1

        if rnd == 3 or s1 >= 2 or s2 >= 2:
            if s1 > s2:
                winner_id, loser_id = p1, p2
            elif s2 > s1:
                winner_id, loser_id = p2, p1
            else:
                for pid in [p1, p2]:
                    await bot.send_message(pid,
                        f"{round_result}\n\n🤝 *БОЙ ЗАВЕРШЁН — НИЧЬЯ!*\n{score_line}\n\nРейтинг не изменился.",
                        parse_mode="Markdown")
                del active_battles[p1]
                del active_battles[p2]
                return
            rating_change = await update_rating(winner_id, loser_id)
            winner_player = await get_player(winner_id)
            loser_player = await get_player(loser_id)
            await bot.send_message(winner_id,
                f"{round_result}\n\n🏆 *ПОБЕДА!*\n{score_line}\n\n📈 Рейтинг: *+{rating_change}* → {winner_player[2]} {get_league(winner_player[2])}",
                parse_mode="Markdown")
            await bot.send_message(loser_id,
                f"{round_result}\n\n💀 *ПОРАЖЕНИЕ*\n{score_line}\n\n📉 Рейтинг: *-{rating_change}* → {loser_player[2]} {get_league(loser_player[2])}",
                parse_mode="Markdown")
            del active_battles[p1]
            del active_battles[p2]
        else:
            for pid in [p1, p2]:
                await bot.send_message(pid,
                    f"{round_result}\n{score_line}\n\n🔴 *Раунд {battle['round']} из 3* — выбери действие:",
                    parse_mode="Markdown",
                    reply_markup=battle_keyboard(battle_id, pid))

async def main():
    await init_db()
    await start_api()
    print("✅ Бот запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())