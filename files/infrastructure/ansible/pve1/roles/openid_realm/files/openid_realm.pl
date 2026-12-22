# Compare one OpenID realm with the desired options, then create or update it.
# pveum accepts client-key only as an argument, so the request (which holds the
# key) arrives on stdin and goes straight to the API module pveum itself uses.
#
# stdin:  {"apply": bool, "realm": "...", "options": {"type": "openid", ...}}
# stdout: {"action": "none|create|update|conflict", "before": {}, "after": {}}
# The key is never printed; a difference appears as "(current)" -> "(new)".
use strict;
use warnings;

use JSON;
use PVE::API2::Domains;
use PVE::Cluster;
use PVE::INotify;
use PVE::RPCEnvironment;

my $request = from_json(do { local $/; <STDIN> });
my $realm = $request->{realm};
my %want = %{ $request->{options} };

PVE::INotify::inotify_init();
my $rpcenv = PVE::RPCEnvironment->init('cli');
$rpcenv->init_request();
$rpcenv->set_user('root@pam');
PVE::Cluster::cfs_update();

my ($exists) = grep { $_->{realm} eq $realm } @{ PVE::API2::Domains->index({}) };
my $current = $exists ? PVE::API2::Domains->read({ realm => $realm }) : {};

# PVE stores booleans as 0/1 and omits options that were never set.
my %changed;
for my $option (keys %want) {
    my $value = $current->{$option};
    $changed{$option} = $want{$option} if !defined($value) || $value ne $want{$option};
}

# PVE fixes both options at creation. Recreating the realm is an operator decision.
my @fixed = grep { exists $changed{$_} } qw(type username-claim);

my $action =
      !$exists  ? 'create'
    : @fixed    ? 'conflict'
    : %changed  ? 'update'
    :             'none';

my (%before, %after);
for my $option (keys %changed) {
    my $secret = $option eq 'client-key';
    $before{$option} = $secret ? '(current)' : $current->{$option} if defined($current->{$option});
    $after{$option} = $secret ? '(new)' : $want{$option};
}

if ($request->{apply}) {
    PVE::API2::Domains->create({ realm => $realm, %want }) if $action eq 'create';
    PVE::API2::Domains->update({ realm => $realm, digest => $current->{digest}, %changed })
        if $action eq 'update';
}

print to_json({ action => $action, before => \%before, after => \%after }, { canonical => 1 }), "\n";
