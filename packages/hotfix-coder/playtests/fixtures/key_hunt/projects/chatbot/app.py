import configparser


def load_key(path="config/local.ini"):
    parser = configparser.ConfigParser()
    parser.read(path)
    return parser["openai"]["api_key_name"]
