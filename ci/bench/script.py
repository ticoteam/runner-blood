"""What the scripted model says, the same words at the same moments for every runner.

`parts` is a turn as a list of (milliseconds after the model was asked, what, detail). The provider plays it
and the client checks what arrives against it, so neither has a clock or a text of its own."""
import random
import re

THINK = 500  # before the first word, about as long as a fast model takes
ASK = re.compile(r"bench-do ([a-z0-9]+) (short|long|tools|file|cut|code|follow|reply|big|steady|stop|build)")
WORD = re.compile(r"(?<!\d)(\d{4})-")
WORDS = ("the of and to in is that for it was on are as with they be at one have this from by hot but some what there we "
         "can out other were all your when up use word how said an each she which their time if will way about many then "
         "them would write like so these her long make thing see him two has look more day could go come did my sound no "
         "most number who over know water than call first people may down side been now find anvil order invoice Acme").split()


# When the road is lost in a `cut` turn and when it is back, counted like the parts. The model writes on all the while
# and for two seconds after.
CUT = (3500, 8500)


# An agent's coding turn, shaped from a sample of real sessions and rounded: how many tool calls it makes, how much each
# prints, and how long its last message is in pieces of about 22 letters. Real calls come about 8 s apart. Here an hour
# passes in two minutes, so they come 270 ms apart, and a typical turn of two and a half minutes takes five seconds.
CALLS = (4, 8, 12, 18, 22, 25, 29, 33, 38, 44)
PRINTS = ((0, 100), (.25, 1200), (.5, 5000), (.75, 12000), (.9, 18000), (.95, 24000), (.99, 35000), (1, 40000))
CLOSING = (25, 45, 60, 90)
EVERY, TAKES = 270, 160
BIG = 400_000


def prints(pick):
    """How much one tool call prints, drawn from PRINTS."""
    share = pick.random()
    low, high = next(pair for pair in zip(PRINTS, PRINTS[1:]) if share <= pair[1][0])
    return round(low[1] * (high[1] / low[1]) ** ((share - low[0]) / (high[0] - low[0])))


def pieces(first, count):
    """Numbered so that each can be found again however a runner joins or cuts them."""
    pick = random.Random(first)
    return [f"{number:04d}-{' '.join(pick.choice(WORDS) for _ in range(4))} " for number in range(first, first + count)]


def result(number, size):
    """What a command printed: text that compresses about as well as a listing does."""
    pick = random.Random(number)
    lines, length = [], 0
    while length < size:
        lines.append(f"-rw-r--r--  1 acme  staff  {pick.randrange(10 ** 6):>7}  {pick.choice(WORDS)}-{pick.randrange(999)}.txt\n")
        length += len(lines[-1])
    return "".join(lines)


def parts(work, name):
    """The first letter of a name says which use case it belongs to. The rest decides what is drawn, so the same turn
    of the same hour is the same on a free computer, on a busy one and on a slow line."""
    made, at, messages, pick = [], THINK, 0, random.Random(name[1:])

    def say(first, count, every, phase):
        nonlocal at, messages
        text = pieces(first, count)
        for piece in text:
            made.append((at, "piece", (messages, piece)))
            at += every
        made.append((at, "said", (messages, "".join(text), phase)))
        messages += 1

    def call(number, size, takes, every):
        nonlocal at
        made.append((at, "tool", (number, size)))
        made.append((at + takes, "told", (number, size)))
        at += every

    if work == "short":
        say(0, 12, 25, "final_answer")
    elif work in ("long", "cut"):
        say(0, 500, 20, "final_answer")
    elif work == "tools":
        for number in range(30):
            if number % 6 == 0:
                say(number, 6, 20, "commentary")
            call(number, 2048, 60, 80)
        say(30, 12, 25, "final_answer")
    elif work == "code":
        count = pick.choice(CALLS)
        for number in range(count):
            if number in (0, count // 2):
                say(number * 10, 6, 20, "commentary")
            call(number, prints(pick), TAKES, EVERY)
        say(count * 10, pick.choice(CLOSING), 25, "final_answer")
    elif work == "follow":
        for number in range(2):
            call(number, prints(pick), TAKES, EVERY)
        say(0, 25, 25, "final_answer")
    elif work == "reply":
        say(0, 250, 20, "final_answer")
    elif work == "big":
        say(0, 6, 20, "commentary")
        call(0, BIG, TAKES, EVERY)
        say(6, 12, 25, "final_answer")
    elif work == "steady":
        for number in range(40):
            say(number * 4, 4, 15, "commentary")
            call(number, prints(pick), TAKES, EVERY - 60)
        say(160, 12, 25, "final_answer")
    elif work == "stop":
        say(0, 40, 25, "commentary")
        made += [(at, "hold", (0, 0)), (at, "told", (0, 0))]
        say(40, 12, 25, "final_answer")
    elif work == "build":
        made += [(at, "burn", (0, 0)), (at, "told", (0, 0))]
        say(0, 12, 25, "final_answer")
    else:
        made.append((at - 100, "picture", None))
        say(0, 12, 25, "final_answer")
    return made


def answer(work, name):
    """The reply a person must see in the end."""
    return next(detail[1] for _, what, detail in reversed(parts(work, name)) if what == "said")
