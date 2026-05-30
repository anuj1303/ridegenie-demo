# Databricks notebook source
# MAGIC %md
# MAGIC # 🛺 India RideGenie — One-Click Install
# MAGIC
# MAGIC This notebook installs the **India RideGenie** demo into *this* workspace:
# MAGIC
# MAGIC | # | Asset | What it is |
# MAGIC |---|-------|-----------|
# MAGIC | 1 | **Data layer** | `rides_enriched`, `ride_zones`, `pickup_hotspots` — ~200K synthetic Indian ride-hailing trips |
# MAGIC | 2 | **Genie Space** | Ask the data questions in plain English (₹, cities, surge) |
# MAGIC | 3 | **AI/BI Dashboard** | INR KPIs + a live pickup-hotspot map |
# MAGIC | 4 | **RideGenie App** | Draw a region on an India map and ask Genie about it |
# MAGIC
# MAGIC **Prereqs:** a running SQL Warehouse (Serverless Starter is fine). Nothing else.

# COMMAND ----------

# MAGIC %pip install git+https://github.com/anuj1303/ridegenie-demo.git
# MAGIC dbutils.library.restartPython()

# COMMAND ----------

import ridegenie
ridegenie.help()
ridegenie.list_demos()

# COMMAND ----------

# MAGIC %md
# MAGIC ## Install
# MAGIC Defaults to catalog `workspace`, schema `india_rides_workshop`, and auto-picks a SQL warehouse.
# MAGIC Override with `catalog=`, `schema=`, `warehouse_id=`, or `install_app=False`.

# COMMAND ----------

ridegenie.install("india-ridegenie")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Done 🎉
# MAGIC The cell above prints links to your **Genie Space**, **Dashboard**, and **App**.
# MAGIC Try in Genie: *“Which cities have the highest GMV and average fare?”*
