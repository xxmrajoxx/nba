-- NBA predictor tables (schema pred). Written by predictor/predict.py after every prediction run;
-- predictor/data.py runs this file first, so it is safe to run any number of times.
--
--   pred.player_game_features    the features behind each player prediction, by group
--   pred.player_prediction       expected points, range, chances of going under, risk and rank
--   pred.team_prediction         each team's predicted score and chance of winning
--   pred.bet_line                lines you entered in the app (with the model's chance at the time)
--   pred.v_player_prediction_result   predictions next to what really happened
--   pred.v_underperformance_ranking   each day's ranking of likely under-performers
--   pred.v_bet_result            your lines next to the result: won, lost, push, profit
--
-- Grain of every player table: game_id + player_id + opponent_team_id.

IF SCHEMA_ID('pred') IS NULL EXEC('CREATE SCHEMA pred');
GO

IF OBJECT_ID('pred.player_game_features') IS NULL
CREATE TABLE pred.player_game_features (
    game_id             CHAR(10) NOT NULL,
    player_id           INT      NOT NULL,
    opponent_team_id    INT      NOT NULL,
    team_id             INT      NOT NULL,
    game_date           DATE     NOT NULL,
    -- form
    pts_last3 FLOAT NULL, pts_last5 FLOAT NULL, pts_last10 FLOAT NULL, pts_last20 FLOAT NULL,
    pts_season FLOAT NULL, pts_weighted FLOAT NULL, pts_last_season FLOAT NULL, pts_swing_last10 FLOAT NULL,
    fg_pct_last10 FLOAT NULL, usage_season FLOAT NULL, minutes_last5 FLOAT NULL, minutes_season FLOAT NULL,
    -- opponent defence
    opp_def_rating_last10 FLOAT NULL, opp_def_rating_season FLOAT NULL, opp_pts_allowed_last10 FLOAT NULL,
    opp_steals_last10 FLOAT NULL, opp_blocks_last10 FLOAT NULL, opp_pace_last10 FLOAT NULL,
    -- team
    team_off_rating_last10 FLOAT NULL, team_net_rating_last10 FLOAT NULL, team_win_pct_last10 FLOAT NULL,
    team_streak FLOAT NULL,
    -- game environment
    is_home BIT NULL, team_rest_days FLOAT NULL, team_back_to_back BIT NULL, net_rating_gap FLOAT NULL,
    -- head to head
    h2h_games FLOAT NULL, h2h_pts FLOAT NULL, h2h_pts_vs_usual FLOAT NULL,
    -- availability
    team_games_missed FLOAT NULL, rotation_minutes_change FLOAT NULL, teammates_out FLOAT NULL,
    teammates_out_pts FLOAT NULL, teammates_newly_out_pts FLOAT NULL,
    -- defensive matchup (his position)
    position_group CHAR(1) NULL, opp_vs_position_ratio_last10 FLOAT NULL, opp_vs_position_ratio_season FLOAT NULL,
    -- scoring suppression
    opp_suppression_ratio_last10 FLOAT NULL, opp_suppression_pts_season FLOAT NULL, his_pts_vs_usual_last10 FLOAT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_pred_features_updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_pred_player_game_features PRIMARY KEY (game_id, player_id, opponent_team_id)
);
GO

IF OBJECT_ID('pred.player_prediction') IS NULL
CREATE TABLE pred.player_prediction (
    game_id             CHAR(10) NOT NULL,
    player_id           INT      NOT NULL,
    opponent_team_id    INT      NOT NULL,
    team_id             INT      NOT NULL,
    game_date           DATE     NOT NULL,
    predicted_at        DATETIME2(0) NOT NULL,
    model_trained_at    DATETIME2(0) NULL,
    status              VARCHAR(40)  NULL,
    likely_out          BIT      NOT NULL,
    baseline_pts        FLOAT NULL,   -- his usual: season average going into the game
    exp_pts             FLOAT NULL,   -- A. expected points (stacked ensemble)
    exp_shortfall       FLOAT NULL,   -- B. usual minus expected (positive = below his usual)
    typical_miss        FLOAT NULL,
    pts_p10 FLOAT NULL, pts_p25 FLOAT NULL, pts_p50 FLOAT NULL, pts_p75 FLOAT NULL, pts_p90 FLOAT NULL,
    prob_under_usual    FLOAT NULL,   -- C. chance of scoring under his usual
    prob_under_80       FLOAT NULL,   --    chance of scoring under 80% of his usual
    under_80_line       FLOAT NULL,
    risk                VARCHAR(12) NULL,
    under_rank          INT NULL,     -- 1 = most likely to under-perform that day
    pred_minutes FLOAT NULL, pred_fga FLOAT NULL, pred_reb FLOAT NULL, pred_ast FLOAT NULL,
    warning_signs       NVARCHAR(500) NULL,
    model_reasons       NVARCHAR(500) NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_pred_player_updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_pred_player_prediction PRIMARY KEY (game_id, player_id, opponent_team_id)
);
GO

IF OBJECT_ID('pred.team_prediction') IS NULL
CREATE TABLE pred.team_prediction (
    game_id             CHAR(10) NOT NULL,
    team_id             INT      NOT NULL,
    opponent_team_id    INT      NOT NULL,
    game_date           DATE     NOT NULL,
    predicted_at        DATETIME2(0) NOT NULL,
    is_home             BIT NOT NULL,
    win_prob            FLOAT NULL,
    pred_pts            FLOAT NULL,
    pred_margin         FLOAT NULL,
    pred_pace           FLOAT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_pred_team_updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_pred_team_prediction PRIMARY KEY (game_id, team_id)
);
GO

IF OBJECT_ID('pred.bet_line') IS NULL
CREATE TABLE pred.bet_line (
    game_id             CHAR(10) NOT NULL,
    player_id           INT      NOT NULL,
    line                FLOAT    NOT NULL,
    game_date           DATE     NOT NULL,
    under_odds          FLOAT NULL,   -- decimal odds offered for the under (e.g. 1.90)
    prob_under          FLOAT NULL,   -- the model's chance when the line was entered
    entered_at          DATETIME2(0) NOT NULL,
    updated_at DATETIME2(0) NOT NULL CONSTRAINT df_pred_bet_updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_pred_bet_line PRIMARY KEY (game_id, player_id, line)
);
GO

CREATE OR ALTER VIEW pred.v_player_prediction_result AS
SELECT
    p.game_date, p.game_id, p.player_id, pl.full_name AS player, p.team_id, p.opponent_team_id,
    p.status, p.likely_out, p.risk, p.under_rank, p.baseline_pts, p.exp_pts, p.pts_p10, p.pts_p90,
    p.prob_under_usual, p.prob_under_80, p.under_80_line,
    l.minutes, l.pts,
    CAST(CASE WHEN l.minutes > 0 THEN 1 ELSE 0 END AS BIT) AS played,
    CASE WHEN l.minutes > 0 THEN CAST(CASE WHEN l.pts < 0.8 * p.baseline_pts THEN 1 ELSE 0 END AS BIT) END AS was_under_80,
    CASE WHEN l.minutes > 0 THEN CAST(CASE WHEN l.pts < p.baseline_pts THEN 1 ELSE 0 END AS BIT) END AS was_under_usual,
    CASE WHEN l.minutes > 0 THEN l.pts - p.exp_pts END AS miss,
    p.predicted_at
FROM pred.player_prediction AS p
JOIN dbo.player AS pl ON pl.player_id = p.player_id
LEFT JOIN dbo.player_game_log AS l ON l.player_id = p.player_id AND l.game_id = p.game_id;
GO

CREATE OR ALTER VIEW pred.v_underperformance_ranking AS
SELECT p.game_date, p.under_rank, pl.full_name AS player, p.team_id, p.opponent_team_id, p.risk,
       p.prob_under_80, p.prob_under_usual, p.baseline_pts, p.exp_pts, p.exp_shortfall, p.warning_signs
FROM pred.player_prediction AS p
JOIN dbo.player AS pl ON pl.player_id = p.player_id
WHERE p.under_rank IS NOT NULL;
GO

CREATE OR ALTER VIEW pred.v_bet_result AS
SELECT
    b.game_date, b.game_id, b.player_id, pl.full_name AS player, b.line, b.under_odds, b.prob_under,
    b.entered_at, l.pts, l.minutes,
    CASE WHEN l.player_id IS NULL AND b.game_date >= CAST(GETDATE() AS DATE) THEN 'pending'
         WHEN l.player_id IS NULL OR l.minutes = 0 THEN 'void'
         WHEN l.pts < b.line THEN 'won'
         WHEN l.pts = b.line THEN 'push'
         ELSE 'lost' END AS result,
    -- profit on a 1-unit stake at the odds entered (void and push return the stake)
    CASE WHEN l.player_id IS NULL AND b.game_date >= CAST(GETDATE() AS DATE) THEN NULL
         WHEN l.player_id IS NULL OR l.minutes = 0 OR l.pts = b.line THEN 0.0
         WHEN l.pts < b.line THEN b.under_odds - 1
         ELSE -1.0 END AS profit
FROM pred.bet_line AS b
JOIN dbo.player AS pl ON pl.player_id = b.player_id
LEFT JOIN dbo.player_game_log AS l ON l.player_id = b.player_id AND l.game_id = b.game_id;
GO
