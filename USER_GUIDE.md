# User Guide

## What This System Does

This system connects work orders to pipe inventory.

When a job is completed:
- the operator enters how many stock bars were pulled
- the operator can record scrap length
- the operator can return reusable remnant length
- stock is updated automatically
- the transaction is logged

## Material Setup

For each material, enter:

- code
- description
- dimensions
- standard stock bar length in millimeters
- stock bars currently available
- reserved bars if any
- reorder threshold
- location

Examples:
- `6000` for 6-meter stock
- `9800` for 9.8-meter stock

## Creating a Work Order

For each work order, enter:

- work order number
- customer
- product
- part
- program if used
- material
- pieces needed
- cut length per piece in millimeters
- status

The system automatically calculates theoretical stock bars needed.

## Starting a Job

From the work queue:

- click `Start` to move a pending job into `in_progress`

## Completing a Job

Open the work order and enter:

- bars pulled from stock
- scrap length total in millimeters
- reusable remnant returned in millimeters

Then click:

- `Complete and Deduct Stock`

## Inventory Adjustments

Use inventory adjustment only for:

- goods received
- recount corrections
- stock corrections

Always enter a reason.

## Material History

Use the material history page to review:

- reservation events
- consumption events
- manual adjustments
- remnant returns

## Important Rules

- do not use fractional data unless it reflects real stock handling
- keep stock bar lengths accurate
- do not expose the app publicly
- back up the database daily

## Current Limitations

- shared login, not per-user accounts
- single app instance only while using SQLite
- no ERP sync
