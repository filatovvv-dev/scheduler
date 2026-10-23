# -*- coding: utf-8 -*-
"""Точка входа Программы формирования графика работы отделения больницы.

Запуск:  python main.py [путь_к_файлу_данных.json]
Сборка .exe для Windows см. build.ps1 / README.md.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.gui.main_window import run  # noqa: E402

if __name__ == "__main__":
    run()
