// Adds the API token in scripts/local/config.yml to the local BookStack. See `task dev:up`.
// Runs inside BookStack with `artisan tinker`, so there is no opening PHP tag.
use BookStack\Api\ApiToken;
use BookStack\Users\Models\User;
use Illuminate\Support\Facades\Hash;

if (!ApiToken::where('token_id', 'local-dev-only')->exists()) {
    (new ApiToken())->forceFill([
        'user_id' => User::where('email', 'admin@admin.com')->firstOrFail()->id,
        'name' => 'Local development',
        'token_id' => 'local-dev-only',
        'secret' => Hash::make('local-dev-only'),
        'expires_at' => ApiToken::defaultExpiry(),
    ])->save();
}
