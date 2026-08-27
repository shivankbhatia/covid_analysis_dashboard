import os
import pandas as pd

file = pd.read_csv('./covid-analytics/data/raw/cdc_cases.csv', low_memory=False)

print(len(file))
