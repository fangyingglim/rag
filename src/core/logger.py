class Logger:
    def __init__(self):
        pass

    def log(self, message: str):
        return print(f"log:: {message}")

    def debug(self, message: str):
        return print(f"debug:: {message}")

    def error(self, message: str):
        return print(f"error:: {message}")


