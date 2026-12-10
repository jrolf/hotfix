from rate import format_label, load_rate


def banner():
    return "%s rate=%s" % (format_label("ada"), load_rate())
