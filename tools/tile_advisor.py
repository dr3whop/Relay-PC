"""Choose one arrow from an observed number grid. No input or screen access."""
from functools import lru_cache


_ROWS = tuple(tuple(range(i, i+4)) for i in range(0, 16, 4))
_COLS = tuple(zip(*_ROWS))
_LINES = {
    "left": _ROWS, "up": _COLS,
    "right": tuple(row[::-1] for row in _ROWS),
    "down": tuple(col[::-1] for col in _COLS),
}


def _board(board):
    if (not isinstance(board, (tuple, list)) or len(board) != 16
            or any(type(v) is not int or v < 0 or v == 1 or v & (v-1) for v in board)):
        raise ValueError("Expected sixteen cells containing zeros or powers of two.")
    return tuple(board)


@lru_cache(maxsize=4096)
def _compress(line):
    values = [v for v in line if v]
    result = []
    gain = i = 0
    while i < len(values):
        v = values[i]
        i += 1
        if i < len(values) and v == values[i]:
            i += 1
            v *= 2
            gain += v
        result.append(v)
    return tuple(result + [0]*(4-len(result))), gain


def _forecast(board, direction):
    result = [0]*16
    points = 0
    for a, b, c, d in _LINES[direction]:
        line, gain = _compress((board[a], board[b], board[c], board[d]))
        result[a], result[b], result[c], result[d] = line
        points += gain
    return tuple(result), points


def forecast(board, direction):
    """Return the predicted row-major grid and points before any random tile."""
    if direction not in _LINES:
        raise ValueError("Expected an arrow direction.")
    return _forecast(_board(board), direction)


def legal(board):
    """Only suggest arrows that would change the current grid."""
    board = _board(board)
    return tuple(d for d in _LINES if _forecast(board, d)[0] != board)


@lru_cache(maxsize=8192)
def _order(line):
    # A line can run in either direction. Disrupting an established sequence
    # of large values costs more than temporarily displacing a small one.
    levels = [v.bit_length()-1 if v else 0 for v in line]
    rise = fall = pairs = 0
    for a, b in zip(levels, levels[1:]):
        if a == b:
            pairs += bool(a)
        elif a > b:
            fall += a**3 - b**3
        else:
            rise += b**3 - a**3
    return 90*pairs - 4*min(rise, fall)


def _value(board):
    # Reward space, mergeable neighbors and large tiles protected in corners.
    corner = max(board[0], board[3], board[12], board[15])
    score = 320*board.count(0) + (corner.bit_length()-1)**3
    for i in range(4):
        score += _order(board[4*i:4*i+4]) + _order(board[i::4])
    return score


def _expected(grid, steps, cache):
    if steps == 1:
        return _value(grid)
    key = grid, steps
    if key in cache:
        return cache[key]
    total = 0
    for i, cell in enumerate(grid):
        if cell:
            continue
        before, after = grid[:i], grid[i+1:]
        for tile, weight in ((2, .9), (4, .1)):
            score, _ = _best(before+(tile,)+after, steps-1, cache)
            total += weight*score
    cache[key] = total / grid.count(0)
    return cache[key]


def _best(grid, steps, cache):
    high, arrow = float("-inf"), None
    near_goal = max(grid) == 1024
    for direction in _LINES:
        future, gain = _forecast(grid, direction)
        if future == grid:
            continue
        if near_goal and 2048 in future:
            return 1000000 + 10000*steps, direction
        score = 2*gain**.5 + _expected(future, steps, cache)
        if score > high:
            high, arrow = score, direction
    return (high, arrow) if arrow else (-100000, None)


def _reason(board, future, gain):
    if 2048 in future and max(board) < 2048:
        return "Combines two 1024 tiles to reach 2048."
    free = future.count(0)-1
    if not free:
        i = future.index(0)
        viable = [v for v in (2,4) if legal(future[:i]+(v,)+future[i+1:])]
        if len(viable) == 2:
            return "Leaves a merge available with either new tile."
        if viable:
            return f"Leaves a merge available if the new tile is {viable[0]}."
        return "The next tile will fill the last square with no merges left."
    space = f"{free} empty {'square' if free == 1 else 'squares'} after the next tile."
    if gain:
        return f"Adds {gain} points with " + space
    if max(future) in (future[0], future[3], future[12], future[15]):
        return f"Protects a corner tile worth {max(future)} with " + space
    return "Leaves " + space


def choose(board):
    """Compare legal moves and the best replies to possible 2 and 4 placements."""
    board = _board(board)
    # Look a third move ahead when few empty squares limit branching.
    # Memoize board values only for this decision.
    depth = 3 if board.count(0) <= 3 else 2
    _, direction = _best(board, depth, {})
    if direction is None:
        return None, "No arrow can change the board."
    return direction, _reason(board, *_forecast(board, direction))
