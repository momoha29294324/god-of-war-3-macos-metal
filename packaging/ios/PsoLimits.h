// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

// Portable TSV envelope, shared with pso_seed.py. The startup working
// set and the resident PSO cache have independent budgets.
enum { G3MaxRecords = 32768, G3MaxManifest = 64 * 1024 * 1024 };
