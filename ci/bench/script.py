"""What the scripted model says, the same words at the same moments for every runner.

`parts` is a turn as a list of (milliseconds after the model was asked, what, detail). The provider plays it
and the client checks what arrives against it, so neither has a clock or a text of its own."""
import random
import re

THINK = 500  # before the first word, about as long as a fast model takes
ASK = re.compile(r"bench-do ([a-z0-9]+) (short|long|tools|file|cut)")
WORD = re.compile(r"(?<!\d)(\d{4})-")
WORDS = ("the of and to in is that for it was on are as with they be at one have this from by hot but some what there we "
         "can out other were all your when up use word how said an each she which their time if will way about many then "
         "them would write like so these her long make thing see him two has look more day could go come did my sound no "
         "most number who over know water than call first people may down side been now find anvil order invoice Acme").split()


# When the road is lost in a `cut` turn and when it is back, counted like the parts. The model writes on all the while
# and for two seconds after.
CUT = (3500, 8500)


def pieces(first, count):
    """Numbered so that each can be found again however a runner joins or cuts them."""
    pick = random.Random(first)
    return [f"{number:04d}-{' '.join(pick.choice(WORDS) for _ in range(4))} " for number in range(first, first + count)]


def result(number):
    """What a command printed: 2 KB that compress about as well as a listing does."""
    pick = random.Random(number)
    lines = []
    while sum(map(len, lines)) < 2048:
        lines.append(f"-rw-r--r--  1 acme  staff  {pick.randrange(10 ** 6):>7}  {pick.choice(WORDS)}-{pick.randrange(999)}.txt\n")
    return "".join(lines)


def parts(work):
    made, at, messages = [], THINK, 0

    def say(first, count, every, phase):
        nonlocal at, messages
        text = pieces(first, count)
        for piece in text:
            made.append((at, "piece", (messages, piece)))
            at += every
        made.append((at, "said", (messages, "".join(text), phase)))
        messages += 1

    if work == "short":
        say(0, 12, 25, "final_answer")
    elif work in ("long", "cut"):
        say(0, 500, 20, "final_answer")
    elif work == "tools":
        for number in range(30):
            if number % 6 == 0:
                say(number, 6, 20, "commentary")
            made.append((at, "tool", number))
            made.append((at + 60, "told", number))
            at += 80
        say(30, 12, 25, "final_answer")
    else:
        made.append((at - 100, "picture", None))
        say(0, 12, 25, "final_answer")
    return made


def answer(work):
    """The reply a person must see in the end."""
    return next(detail[1] for _, what, detail in reversed(parts(work)) if what == "said")
