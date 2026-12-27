-- Game totals model tables (schema tot). Written by totals/; safe to run any number of times.
--
--   tot.game_score        quarter scores, so overtime can be removed        (from ESPN)
--   tot.odds              each bookmaker's total, spread and prices         (from ESPN)
--   tot.official          the referees of each game                         (from ESPN)
--   tot.player_game       EVERY player's box score (dbo.player_game_log only holds players in dbo.player)
--   tot.injury            injury report, one snapshot per prediction run    (from ESPN)
--   tot.prediction        the model's predictions. Frozen at tip-off: never rewritten afterwards
--   tot.v_result          predictions next to what really happened

IF SCHEMA_ID('tot') IS NULL EXEC('CREATE SCHEMA tot');
GO
IF OBJECT_ID('tot.game_score') IS NULL
CREATE TABLE tot.game_score (
    game_id CHAR(10) NOT NULL CONSTRAINT pk_tot_game_score PRIMARY KEY,
    espn_id VARCHAR(12) NOT NULL,
    neutral_site BIT NULL,
    home_reg_pts INT NULL, away_reg_pts INT NULL,      -- points after four quarters
    home_h1_pts INT NULL, away_h1_pts INT NULL,        -- first half
    home_pts INT NULL, away_pts INT NULL,              -- final, overtime included
    ot_periods INT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_game_score DEFAULT SYSUTCDATETIME()
);
GO
IF OBJECT_ID('tot.odds') IS NULL
CREATE TABLE tot.odds (
    game_id CHAR(10) NOT NULL,
    provider VARCHAR(80) NOT NULL,
    total FLOAT NULL, home_spread FLOAT NULL,          -- latest / closing. home_spread -5.5 = home favoured by 5.5
    over_odds FLOAT NULL, under_odds FLOAT NULL,       -- decimal odds
    home_ml FLOAT NULL, away_ml FLOAT NULL,            -- decimal odds to win
    total_open FLOAT NULL, home_spread_open FLOAT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_odds DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_tot_odds PRIMARY KEY (game_id, provider)
);
GO
IF OBJECT_ID('tot.official') IS NULL
CREATE TABLE tot.official (
    game_id CHAR(10) NOT NULL, official VARCHAR(80) NOT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_official DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_tot_official PRIMARY KEY (game_id, official)
);
GO
-- Which games have been asked for already (some have no odds or officials: don't ask forever).
IF OBJECT_ID('tot.fetched') IS NULL
CREATE TABLE tot.fetched (
    game_id CHAR(10) NOT NULL, dataset VARCHAR(20) NOT NULL, n_rows INT NOT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_fetched DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_tot_fetched PRIMARY KEY (game_id, dataset)
);
GO
IF OBJECT_ID('tot.player_game') IS NULL
CREATE TABLE tot.player_game (
    player_id INT NOT NULL, game_id CHAR(10) NOT NULL,
    player VARCHAR(80) NOT NULL, season CHAR(7) NOT NULL, game_date DATE NOT NULL, team_id INT NOT NULL,
    minutes FLOAT NULL, pts INT NULL, fga INT NULL, fg3a INT NULL, fta INT NULL, oreb INT NULL, dreb INT NULL,
    ast INT NULL, tov INT NULL, stl INT NULL, blk INT NULL, pf INT NULL, plus_minus FLOAT NULL,
    off_rating FLOAT NULL, def_rating FLOAT NULL, usg_pct FLOAT NULL, ts_pct FLOAT NULL, pace FLOAT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_player_game DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_tot_player_game PRIMARY KEY (player_id, game_id)
);
GO
IF OBJECT_ID('tot.injury') IS NULL
CREATE TABLE tot.injury (
    snapshot_at DATETIME2(0) NOT NULL, team_id INT NOT NULL, player VARCHAR(80) NOT NULL,
    status VARCHAR(40) NULL, detail VARCHAR(400) NULL, reported_at DATETIME2(0) NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_injury DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_tot_injury PRIMARY KEY (snapshot_at, team_id, player)
);
GO
-- The latest prediction made BEFORE tip-off. This is the one that is graded.
IF OBJECT_ID('tot.prediction') IS NULL
CREATE TABLE tot.prediction (
    game_id CHAR(10) NOT NULL CONSTRAINT pk_tot_prediction PRIMARY KEY,
    season CHAR(7) NOT NULL, game_date DATE NOT NULL, tip_utc DATETIME2(0) NOT NULL,
    predicted_at DATETIME2(0) NOT NULL, trained_at DATETIME2(0) NULL,     -- UTC
    home_team_id INT NOT NULL, away_team_id INT NOT NULL,
    pred_total FLOAT NOT NULL,           -- the model on its own, overtime allowed for (compare with a line)
    pred_reg_total FLOAT NOT NULL,       -- regulation only
    pred_home FLOAT NOT NULL, pred_away FLOAT NOT NULL,
    low10 INT NOT NULL, high90 INT NOT NULL, p_overtime FLOAT NOT NULL,
    home_win_prob FLOAT NOT NULL,
    line FLOAT NULL, line_open FLOAT NULL, over_odds FLOAT NULL, under_odds FLOAT NULL,
    spread FLOAT NULL, home_ml FLOAT NULL, away_ml FLOAT NULL, mkt_home_win FLOAT NULL,
    gap FLOAT NULL,                      -- pred_total - line
    p_over FLOAT NULL,                   -- chance of the over, leaning on the bookmaker (see README)
    pick VARCHAR(5) NULL, tier VARCHAR(10) NULL,    -- Over/Under; Big gap, Small gap, Pass
    home_out NVARCHAR(600) NULL, away_out NVARCHAR(600) NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_prediction DEFAULT SYSUTCDATETIME()
);
GO
-- Every run, never overwritten: shows how the prediction and the line moved during the day.
IF OBJECT_ID('tot.prediction_log') IS NULL
CREATE TABLE tot.prediction_log (
    game_id CHAR(10) NOT NULL, predicted_at DATETIME2(0) NOT NULL,
    pred_total FLOAT NOT NULL, line FLOAT NULL, home_win_prob FLOAT NULL, pick VARCHAR(5) NULL, tier VARCHAR(10) NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_tot_prediction_log DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_tot_prediction_log PRIMARY KEY (game_id, predicted_at)
);
GO
CREATE OR ALTER VIEW tot.v_result AS
WITH books AS (    -- closing line: the median bookmaker
    SELECT DISTINCT game_id, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY total) OVER (PARTITION BY game_id) AS line_close
    FROM tot.odds
    WHERE total BETWEEN 170 AND 280 AND provider NOT IN ('accuscore', 'numberfire', 'teamrankings')
)
SELECT p.game_id, p.season, p.game_date, h.abbreviation AS home, a.abbreviation AS away, p.predicted_at, p.tip_utc,
       p.pred_total, p.pred_home, p.pred_away, p.low10, p.high90, p.home_win_prob, p.mkt_home_win,
       p.line, p.over_odds, p.under_odds, p.gap, p.p_over, p.pick, p.tier, b.line_close,
       g.home_pts, g.away_pts, g.home_pts + g.away_pts AS total, g.home_reg_pts + g.away_reg_pts AS reg_total, g.ot_periods,
       g.home_pts + g.away_pts - p.pred_total AS miss,
       g.home_pts + g.away_pts - p.line AS line_miss,
       CASE WHEN g.home_reg_pts IS NULL OR p.pick IS NULL THEN NULL
            WHEN g.home_pts + g.away_pts = p.line THEN 'push'
            WHEN (g.home_pts + g.away_pts > p.line AND p.pick = 'Over') OR (g.home_pts + g.away_pts < p.line AND p.pick = 'Under') THEN 'won'
            ELSE 'lost' END AS result,
       CASE WHEN g.home_reg_pts IS NULL OR p.pick IS NULL THEN NULL
            WHEN g.home_pts + g.away_pts = p.line THEN 0.0
            WHEN g.home_pts + g.away_pts > p.line AND p.pick = 'Over' THEN COALESCE(p.over_odds, 1.909) - 1
            WHEN g.home_pts + g.away_pts < p.line AND p.pick = 'Under' THEN COALESCE(p.under_odds, 1.909) - 1
            ELSE -1.0 END AS profit,
       -- points the line moved our way after the prediction (positive = we had the better number)
       CASE p.pick WHEN 'Over' THEN b.line_close - p.line WHEN 'Under' THEN p.line - b.line_close END AS line_value,
       CASE WHEN g.home_reg_pts IS NULL THEN NULL
            WHEN (p.home_win_prob >= 0.5 AND g.home_pts > g.away_pts) OR (p.home_win_prob < 0.5 AND g.home_pts < g.away_pts)
            THEN 1 ELSE 0 END AS winner_right
FROM tot.prediction AS p
JOIN dbo.team AS h ON h.team_id = p.home_team_id
JOIN dbo.team AS a ON a.team_id = p.away_team_id
LEFT JOIN tot.game_score AS g ON g.game_id = p.game_id AND g.home_reg_pts IS NOT NULL
LEFT JOIN books AS b ON b.game_id = p.game_id;
GO
