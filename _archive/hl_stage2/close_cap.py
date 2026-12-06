"""Cap a close by the leader's own sleeve, the exchange's net on that coin, and the fill size."""


def capped_close_size(sleeve_signed, exchange_net, fill_size, close_side):
    # a BUY closes a short and a SELL closes a long: the side being reduced must be the same on both
    reduces_short = close_side == "BUY"
    sleeve_side_ok = sleeve_signed < 0 if reduces_short else sleeve_signed > 0
    exchange_side_ok = exchange_net < 0 if reduces_short else exchange_net > 0
    if not (sleeve_side_ok and exchange_side_ok):
        return 0.0
    return min(abs(sleeve_signed), abs(exchange_net), abs(fill_size))
